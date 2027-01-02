"""Pictures: loading, colour separation, outlines, stitch types and line drawings."""

import io
import math

import numpy as np
import pytest
import shapely
from PIL import Image, ImageDraw, ImageFilter
from shapely.geometry import LineString, Point, box

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import StitchType, rotation
from vibe_embroidery.core.project_io import load_project, save_project
from vibe_embroidery.core.stitchplan import Role
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.imaging.graphics import (
    Choice,
    Use,
    build_elements,
    trace_graphic,
)
from vibe_embroidery.imaging.lineart import (
    LineOptions,
    LineStyle,
    build_line_elements,
    trace_lines,
)
from vibe_embroidery.imaging.loader import Picture, PictureError, crop_margins, load_picture
from vibe_embroidery.imaging.segment import TRANSPARENT, remove_small, segment
from vibe_embroidery.imaging.shapes import centre_lines, extend_under, split_by_width
from vibe_embroidery.imaging.vectorize import trace_areas

WHITE, RED, BLUE, BLACK, YELLOW = (
    (255, 255, 255), (220, 30, 40), (30, 60, 190), (0, 0, 0), (250, 210, 40)
)  # fmt: skip


def draw(paint, size=600, background=WHITE, jpeg=None, blur=0.0):
    """A smooth-edged test picture; ``paint`` draws in coordinates from 0 to 100."""
    scale = 4 * size / 100
    mode = "RGBA" if background is None else "RGB"
    image = Image.new(mode, (4 * size, 4 * size), background or (0, 0, 0, 0))
    paint(ImageDraw.Draw(image), scale)
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    if jpeg:
        stream = io.BytesIO()
        image.save(stream, "JPEG", quality=jpeg)
        image = Image.open(stream)
    return Picture.from_image(image)


def disc(pen, scale, x, y, radius, colour):
    pen.ellipse([(x - radius) * scale, (y - radius) * scale,
                 (x + radius) * scale, (y + radius) * scale], fill=colour)  # fmt: skip


def rectangle(pen, scale, x1, y1, x2, y2, colour):
    pen.rectangle([x1 * scale, y1 * scale, x2 * scale, y2 * scale], fill=colour)


def stroke(pen, scale, points, width, colour=BLACK):
    pen.line([(x * scale, y * scale) for x, y in points], fill=colour,
             width=round(width * scale), joint="curve")  # fmt: skip
    for x, y in points:
        disc(pen, scale, x, y, width / 2, colour)


def target(pen, scale):
    """A red disc with a blue one inside, both on the background."""
    disc(pen, scale, 50, 50, 40, RED)
    disc(pen, scale, 50, 50, 18, BLUE)


def choices(tracing):
    return [Choice(a.use, a.thread) for a in tracing.areas]


# Loading ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["a.png", "a.jpg", "a.bmp", "a.gif", "a.webp", "a.tiff"])
def test_raster_formats(tmp_path, name):
    Image.new("RGB", (30, 20), RED).save(tmp_path / name)
    picture = load_picture(tmp_path / name)
    assert (picture.width, picture.height) == (30, 20)
    assert np.abs(picture.pixels[10, 10, :3].astype(int) - RED).max() < 12


def test_svg(tmp_path):
    path = tmp_path / "a.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
        '<rect width="10" height="10" fill="#dc1e28"/></svg>'
    )
    picture = load_picture(path)
    assert picture.width == 2 * picture.height == 2400
    assert tuple(picture.pixels[600, 300]) == (*RED, 255)
    assert picture.pixels[600, 1800, 3] == 0


def test_photo_orientation_is_respected(tmp_path):
    image = Image.new("RGB", (30, 20), RED)
    exif = image.getexif()
    exif[0x0112] = 6  # rotated by 90 degrees
    image.save(tmp_path / "a.jpg", exif=exif)
    assert load_picture(tmp_path / "a.jpg").height == 30


@pytest.mark.parametrize("name", ["a.png", "a.svg"])
def test_unreadable_pictures(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"this is not a picture")
    with pytest.raises(PictureError):
        load_picture(path)
    with pytest.raises(PictureError):
        load_picture(tmp_path / f"missing-{name}")


# Colours ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quality",
    [
        {},
        {"jpeg": 60},
        {"jpeg": 85, "blur": 1.2},
        {"size": 200, "jpeg": 70},
        {"size": 400, "jpeg": 50},
    ],
)
def test_edges_do_not_produce_additional_colours(quality):
    result = segment(draw(target, **quality), 80.0)
    assert len(result.palette) == 3
    assert result.palette[result.background][0] > 245


def test_number_of_colours_can_be_chosen():
    def paint(pen, scale):
        for i in range(8):
            rectangle(pen, scale, 10 * i + 5, 10, 10 * i + 15, 90, (30 * i, 255 - 30 * i, 128))

    picture = draw(paint)
    assert len(segment(picture, 80.0, colours=3).palette) == 3
    assert len(segment(picture, 80.0, colours=5).palette) == 5


def test_background_and_equal_colour_inside_are_separate():
    def paint(pen, scale):
        disc(pen, scale, 50, 50, 40, RED)
        disc(pen, scale, 50, 50, 15, WHITE)

    result = segment(draw(paint), 80.0)
    assert len(result.palette) == 3
    inside = result.labels[result.labels.shape[0] // 2, result.labels.shape[1] // 2]
    assert inside != result.background
    assert result.palette[inside] == result.palette[result.background]


def test_transparent_pictures_have_no_background():
    result = segment(draw(target, background=None), 80.0)
    assert result.background is None
    assert len(result.palette) == 2
    assert result.labels[0, 0] == -1


@pytest.mark.parametrize("background", [WHITE, (0, 0, 0, 0)], ids=["paper", "transparent"])
@pytest.mark.parametrize("with_blue", [False, True], ids=["square", "badge"])
def test_cropping_does_not_make_the_motif_the_background(background, with_blue):
    image = Image.new("RGBA", (1600, 1600), background)
    image.paste(RED, (160, 160, 1440, 1440))
    if with_blue:
        image.paste(BLUE, (480, 480, 1120, 1120))
    tracing = trace_graphic(crop_margins(Picture.from_image(image)), 60)
    sewn = {area.rgb for area in tracing.areas if area.use is Use.EMBROIDER}
    assert sewn == ({RED, BLUE} if with_blue else {RED})


@pytest.mark.parametrize("colours", [0, 16], ids=["automatic", "manual"])
def test_small_accent_keeps_its_colour_until_the_area_filter(colours):
    image = Image.new("RGB", (1000, 1000), WHITE)
    image.paste(BLUE, (100, 100, 900, 900))
    image.paste(RED, (485, 485, 515, 515))  # 9 mm2, only 0.09 percent of the picture
    picture = Picture.from_image(image)
    result = segment(picture, 100, colours=colours, min_area=0.2)
    centre = tuple(np.array(result.labels.shape) // 2)
    assert result.palette[result.labels[centre]] == RED
    filtered = segment(picture, 100, colours=colours, min_area=10)
    assert filtered.palette[filtered.labels[centre]] == BLUE
    assert RED not in filtered.palette


def test_rare_accent_in_enlarged_picture():
    image = Image.new("RGB", (100, 100), WHITE)
    image.paste(BLUE, (10, 10, 90, 90))
    image.paste(RED, (50, 50, 53, 53))
    tracing = trace_graphic(Picture.from_image(image), 100, min_area=0.2)
    accent = next(a for a in tracing.areas if a.geometry.contains(Point(1.5, 1.5)))
    assert accent.use is Use.EMBROIDER
    r, g, b = accent.rgb
    assert r > 200 and max(g, b) < 60


@pytest.mark.parametrize("width", [1, 2])
@pytest.mark.parametrize(("ground", "line"), [(BLUE, RED), (WHITE, BLUE)], ids=["patch", "paper"])
def test_thin_stripe_in_a_small_picture_keeps_its_colour(ground, line, width):
    # One or two pixels are never surrounded by their own colour, but 48 mm are worth sewing.
    image = Image.new("RGB", (80, 80), WHITE)
    image.paste(ground, (8, 8, 72, 72))
    image.paste(line, (16, 30, 64, 30 + width))
    result = segment(Picture.from_image(image), 80.0)
    row, column = round((30 + width / 2) * result.resolution), result.labels.shape[1] // 2
    found = np.array(result.palette[result.labels[row, column]])
    # Enlarging the picture blends a single pixel a little with its surroundings.
    assert np.abs(found - line).max() < 60
    assert len(result.palette) == len({WHITE, ground, line})


def test_small_specks_are_removed():
    labels = np.zeros((50, 50), dtype=np.int16)
    labels[10:12, 10:12] = 1
    labels[30:40, 30:40] = 2
    cleaned = remove_small(labels, 20)
    assert not (cleaned == 1).any()
    assert (cleaned == 2).sum() == 100


def test_all_patches_below_minimum_leave_nothing_to_sew():
    board = np.indices((10, 10)).sum(axis=0) % 2
    pixels = np.array([RED, BLUE], dtype=np.uint8)[board]
    picture = Picture.from_image(
        Image.fromarray(pixels).resize((120, 120), Image.Resampling.NEAREST)
    )
    assert len(segment(picture, 10, min_area=0.2).palette) == 2
    tracing = trace_graphic(picture, 10, min_area=1.5)
    assert (tracing.segmentation.labels == TRANSPARENT).all()
    assert tracing.segmentation.background is None
    assert tracing.areas == ()
    assert build_elements(tracing, choices(tracing)) == []


# Outlines -----------------------------------------------------------------------


def test_outlines_match_the_drawing():
    tracing = trace_graphic(draw(target), 100.0)
    red, blue = (next(a for a in tracing.areas if a.rgb[i] > 150 and a.rgb[1] < 100)
                 for i in (0, 2))  # fmt: skip
    ring = Point(0, 0).buffer(40).difference(Point(0, 0).buffer(18))
    assert red.geometry.symmetric_difference(ring).area < 0.01 * ring.area
    assert blue.geometry.hausdorff_distance(Point(0, 0).buffer(18)) < 0.25


def test_neighbouring_areas_share_their_border():
    def paint(pen, scale):
        rectangle(pen, scale, 0, 0, 100, 100, RED)
        pen.polygon([(30 * scale, 0), (100 * scale, 60 * scale), (100 * scale, 0)], fill=BLUE)
        disc(pen, scale, 45, 45, 22, YELLOW)

    areas = [a.geometry for a in trace_graphic(draw(paint), 100.0).areas]
    assert len(areas) == 3
    assert shapely.union_all(areas).area == pytest.approx(100.0 * 100.0, rel=1e-3)
    assert sum(a.area for a in areas) == pytest.approx(100.0 * 100.0, rel=1e-3)


def test_corners_stay_sharp():
    picture = draw(lambda pen, scale: rectangle(pen, scale, 20, 30, 80, 70, RED))
    red = next(a for a in trace_graphic(picture, 100.0).areas if a.rgb[1] < 100)
    assert red.geometry.hausdorff_distance(box(-30, -20, 30, 20)) < 0.25
    assert len(red.geometry.exterior.coords if red.geometry.geom_type == "Polygon"
               else shapely.get_coordinates(red.geometry)) < 24  # fmt: skip


def test_tracing_a_checkerboard():
    labels = np.indices((20, 20)).sum(axis=0) // 1 % 2
    areas = trace_areas(np.kron(labels, np.ones((10, 10), dtype=np.int16)).astype(np.int16), 10.0)
    assert sum(a.area for a in areas) == pytest.approx(20.0 * 20.0, rel=1e-3)


# Shapes -------------------------------------------------------------------------


def test_wide_body_and_thin_legs_are_separated():
    creature = shapely.union_all([box(0, 0, 40, 20), box(5, 19, 7, 45), box(33, 19, 35, 45)])
    body, thin = split_by_width(creature, 6.0)
    assert body.area == pytest.approx(800.0, rel=0.02)
    assert thin.area == pytest.approx(2 * 2 * 25.6, rel=0.05)
    assert len(shapely.get_parts(thin)) == 2


def test_plain_shapes_are_not_split():
    body, thin = split_by_width(box(0, 0, 40, 20), 6.0)
    assert thin.is_empty
    assert body.equals(box(0, 0, 40, 20))


def test_areas_continue_under_later_ones():
    lower, upper = box(0, 0, 10, 10), box(10, 0, 20, 10)
    result = extend_under(lower, upper, 0.5, 0.0)
    assert result.area == pytest.approx(105.0)
    assert extend_under(lower, shapely.Polygon(), 0.5, 0.0).equals(lower)


def test_covered_holes_are_closed():
    hole = box(4, 4, 6, 6)
    lower = box(0, 0, 10, 10).difference(hole)
    assert extend_under(lower, hole, 0.1, 10.0).area == pytest.approx(100.0)
    assert extend_under(lower, box(30, 30, 40, 40), 0.1, 10.0).area == pytest.approx(96.0)


def test_centre_lines_of_a_cross_meet_in_one_point():
    cross = (
        LineString([(-20, 0), (20, 0)]).buffer(1).union(LineString([(0, -20), (0, 20)]).buffer(1))
    )
    lines = centre_lines(cross)
    assert len(lines) == 4
    ends = [tuple(np.round(line[i], 6)) for line in lines for i in (0, -1)]
    middle = max(set(ends), key=ends.count)
    assert ends.count(middle) == 4
    assert math.dist(middle, (0, 0)) < 0.15  # the lines are sampled every 0.2 mm
    # Four arms of 20 mm that reach a little into the round ends of 1 mm
    assert 80.0 < sum(LineString(line).length for line in lines) < 84.0


def test_centre_line_of_a_ring_is_closed():
    lines = centre_lines(Point(0, 0).buffer(11).difference(Point(0, 0).buffer(9)))
    assert len(lines) == 1
    assert np.allclose(lines[0][0], lines[0][-1])
    assert LineString(lines[0]).length == pytest.approx(2 * math.pi * 10, rel=0.02)


# Graphics -----------------------------------------------------------------------


def test_stitch_types_follow_the_width():
    def paint(pen, scale):
        disc(pen, scale, 25, 25, 18, RED)  # wide
        stroke(pen, scale, [(10, 60), (90, 60)], 3, RED)  # medium
        stroke(pen, scale, [(10, 80), (90, 80)], 0.5, RED)  # thin

    tracing = trace_graphic(draw(paint, size=1200), 100.0)
    kinds = [e.settings.stitch_type for e in build_elements(tracing, choices(tracing))]
    assert kinds == [StitchType.FILL, StitchType.SATIN, StitchType.RUN]


def test_background_is_skipped_and_every_thread_is_used_once():
    tracing = trace_graphic(draw(target), 80.0)
    elements = build_elements(tracing, choices(tracing))
    assert len(elements) == 2
    plan = Planner().plan(Document().add(elements))
    assert len(plan.colour_blocks) == 2


def test_skipped_colours_leave_no_trace():
    tracing = trace_graphic(draw(target), 80.0)
    nothing = [Choice(Use.SKIP, a.thread) for a in tracing.areas]
    assert build_elements(tracing, nothing) == []


def test_pictures_can_be_turned_and_saved(tmp_path):
    """Areas that touch each other stay sewable when rounding moves their corners."""

    def paint(pen, scale):
        disc(pen, scale, 50, 50, 42, YELLOW)
        rectangle(pen, scale, 25, 68, 42, 85, BLACK)

    tracing = trace_graphic(draw(paint, size=300), 60.0)
    document = Document().add(build_elements(tracing, choices(tracing)))
    for degrees in range(10, 90, 10):
        turned = document.transform([e.id for e in document.elements], rotation(degrees))
        plan = Planner().plan(turned)
        assert len(plan.colour_blocks) == 2
        save_project(turned, tmp_path / "turned.vemb")
        again = Planner().plan(load_project(tmp_path / "turned.vemb"))
        assert np.array_equal(plan.flat.xy, again.flat.xy)


def test_picture_as_applique():
    tracing = trace_graphic(draw(target), 120.0, applique=True)
    assert [a.use for a in tracing.areas].count(Use.APPLIQUE) == 2
    lower, upper = build_elements(tracing, choices(tracing))
    # The lower piece has no hole where the upper one covers it.
    assert lower.geometry.area > upper.geometry.area
    assert len(shapely.get_parts(lower.geometry)[0].interiors) == 0
    plan = Planner().plan(Document().add([lower, upper]))
    assert [b.role for b in plan.colour_blocks] == [Role.PLACEMENT, Role.TACKDOWN, Role.COVER] * 2


def test_dark_outlines_cover_the_edge_of_the_fabric():
    def paint(pen, scale):
        disc(pen, scale, 50, 50, 40, BLACK)
        disc(pen, scale, 50, 50, 36, RED)

    tracing = trace_graphic(draw(paint), 100.0, applique=True)
    elements = build_elements(tracing, choices(tracing))
    assert [e.is_applique for e in elements] == [True, False]
    radius = math.sqrt(elements[0].geometry.area / math.pi)
    assert 37.0 < radius < 39.0  # ends below the middle of the outline
    roles = [b.role for b in Planner().plan(Document().add(elements)).colour_blocks]
    assert roles == [Role.PLACEMENT, Role.TACKDOWN, Role.NORMAL]


def test_small_areas_are_never_cut_from_fabric():
    def paint(pen, scale):
        disc(pen, scale, 35, 50, 25, RED)
        disc(pen, scale, 85, 50, 2.5, RED)

    tracing = trace_graphic(draw(paint), 100.0, applique=True)
    elements = build_elements(tracing, choices(tracing))
    assert [e.settings.stitch_type for e in elements] == [StitchType.APPLIQUE, StitchType.SATIN]


# Line drawings ---------------------------------------------------------------------


def house(pen, scale):
    stroke(pen, scale, [(20, 80), (20, 40), (50, 15), (80, 40), (80, 80), (20, 80)], 1.5)
    stroke(pen, scale, [(20, 40), (80, 40)], 1.5)


def uneven_light(picture):
    height, width = picture.pixels.shape[:2]
    y, x = np.mgrid[0:height, 0:width]
    light = 0.45 + 0.5 * x / width * (1.0 - 0.4 * y / height)
    noise = np.random.default_rng(3).normal(0, 5, (height, width))
    grey = picture.pixels[..., 0] * 0.7 + 60
    values = np.clip(grey * light + noise, 0, 255).astype(np.uint8)
    return Picture.from_image(Image.fromarray(values))


@pytest.mark.parametrize("prepare", [lambda p: p, uneven_light], ids=["clean", "photo"])
def test_line_drawing(prepare):
    options = LineOptions(style=LineStyle.RUN, passes=1)
    tracing = trace_lines(prepare(draw(house)), 100.0, options)
    elements = build_line_elements(tracing, tracing.thread, options)
    assert [e.settings.stitch_type for e in elements] == [StitchType.RUN]
    expected = LineString([(-30, 30), (-30, -10), (0, -35), (30, -10), (30, 30), (-30, 30)]).union(
        LineString([(-30, -10), (30, -10)])
    )
    assert elements[0].geometry.length == pytest.approx(expected.length, rel=0.03)
    assert elements[0].geometry.hausdorff_distance(expected) < 0.8
    # All lines are connected, so nothing needs to be trimmed.
    assert Planner().plan(Document().add(elements)).stats.trims == 0


def test_light_lines_on_dark_ground():
    def paint(pen, scale):
        rectangle(pen, scale, 0, 0, 100, 100, BLACK)
        stroke(pen, scale, [(20, 50), (80, 50)], 2, WHITE)

    options = LineOptions(invert=True)
    tracing = trace_lines(draw(paint), 100.0, options)
    assert tracing.ink.area == pytest.approx(60 * 2 + math.pi, rel=0.1)
    assert tracing.thread.name == "White"


@pytest.mark.parametrize("style", list(LineStyle))
def test_line_styles(style):
    options = LineOptions(style=style, line_width=2.0)
    tracing = trace_lines(draw(house), 100.0, options)
    elements = build_line_elements(tracing, tracing.thread, options)
    plan = Planner().plan(Document().add(elements))
    assert len(plan.flat) > 50
    assert plan.stats.trims == 0


def test_solid_parts_of_a_drawing_are_filled():
    def paint(pen, scale):
        house(pen, scale)
        disc(pen, scale, 50, 60, 10, BLACK)

    options = LineOptions()
    tracing = trace_lines(draw(paint), 100.0, options)
    kinds = [e.settings.stitch_type for e in build_line_elements(tracing, tracing.thread, options)]
    assert kinds == [StitchType.FILL, StitchType.RUN]


def test_empty_page():
    options = LineOptions()
    tracing = trace_lines(draw(lambda pen, scale: None), 100.0, options)
    build_line_elements(tracing, tracing.thread, options)


def test_places_where_lines_meet_are_not_solid():
    """Leaves and twigs meet at small angles, which makes a thick spot."""

    def twig(pen, scale):
        for angle in (-14, 0, 14):
            x, y = 80 * math.cos(math.radians(angle)), 80 * math.sin(math.radians(angle))
            stroke(pen, scale, [(10, 50), (10 + x, 50 + y)], 1.5)

    options = LineOptions()
    tracing = trace_lines(draw(twig), 100.0, options)
    kinds = {e.settings.stitch_type for e in build_line_elements(tracing, tracing.thread, options)}
    assert kinds == {StitchType.RUN}


def test_small_dots_on_a_line_stay_solid():
    def eye(pen, scale):
        stroke(pen, scale, [(10, 50), (90, 50)], 1.5)
        disc(pen, scale, 50, 50, 3, BLACK)

    options = LineOptions()
    tracing = trace_lines(draw(eye), 100.0, options)
    kinds = [e.settings.stitch_type for e in build_line_elements(tracing, tracing.thread, options)]
    assert kinds == [StitchType.SATIN, StitchType.RUN]
