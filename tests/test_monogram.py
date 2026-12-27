"""Monograms: layouts, frames, recipes and sewability."""

import json
import math
from dataclasses import replace

import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Point, box

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import StitchType
from vibe_embroidery.core.stitchplan import Role
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.digitize.quality import coverage
from vibe_embroidery.lettering.envelope import diamond_cells, round_cells
from vibe_embroidery.lettering.fonts import bundled_fonts
from vibe_embroidery.lettering.frames import FrameShape, make_frame
from vibe_embroidery.lettering.monogram import (
    FrameStyle,
    Layout,
    LetterStyle,
    MonogramError,
    MonogramSpec,
    build_monogram,
    is_monogram,
    spec_from_recipe,
    spec_to_recipe,
)

RED, BLUE = (next(t for t in janome_chart() if t.code == c) for c in ("225", "207"))
SANS = "Montserrat|Bold"


def outline(elements):
    return shapely.union_all([e.geometry for e in elements])


def size(elements):
    low_x, low_y, high_x, high_y = outline(elements).bounds
    return high_x - low_x, high_y - low_y


# Layouts -----------------------------------------------------------------------


def test_line_has_the_requested_height_and_is_centred():
    elements = build_monogram(MonogramSpec("HEIM", Layout.LINE, SANS, size=20.0))
    assert len(elements) == 1
    assert size(elements)[1] == pytest.approx(20.0, rel=0.01)
    low_x, low_y, high_x, high_y = elements[0].geometry.bounds
    assert (low_x + high_x, low_y + high_y) == pytest.approx((0.0, 0.0), abs=1e-6)


def test_every_letter_can_have_its_own_thread():
    spec = MonogramSpec("AB", Layout.LINE, SANS, threads=(RED, BLUE))
    assert [e.thread for e in build_monogram(spec)] == [RED, BLUE]


def test_classic_layout_has_a_larger_middle_letter():
    left, middle, right = build_monogram(MonogramSpec("HHH", Layout.CLASSIC, SANS, size=50.0))
    assert size([middle])[1] == pytest.approx(50.0, rel=0.01)
    assert size([left])[1] == size([right])[1] == pytest.approx(31.0, rel=0.01)
    assert left.geometry.bounds[2] < middle.geometry.bounds[0]


@pytest.mark.parametrize("text", ["ABC", "MSR", "WOW", "III"])
def test_round_layout_stays_within_the_circle(text):
    elements = build_monogram(MonogramSpec(text, Layout.ROUND, SANS, size=60.0))
    circle = Point(0, 0).buffer(30.3, quad_segs=64)
    assert outline(elements).difference(circle).area < 0.05
    assert not outline(elements[:1]).intersects(outline(elements[1:2]))


def test_diamond_layout_stays_within_the_diamond():
    elements = build_monogram(MonogramSpec("KTB", Layout.DIAMOND, SANS, size=60.0))
    diamond = shapely.Polygon([(0, -30), (31.5, 0), (0, 30), (-31.5, 0)]).buffer(0.1)
    assert outline(elements).difference(diamond).area < 0.05


def test_overlapping_letters_do_not_lie_on_top_of_each_other():
    first, second = build_monogram(MonogramSpec("JR", Layout.OVERLAP, SANS, size=50.0))
    assert first.geometry.intersection(second.geometry).area < 1e-6
    assert first.geometry.distance(second.geometry) == pytest.approx(0.7, abs=0.05)


@pytest.mark.parametrize("below", [False, True])
def test_text_on_an_arc_follows_the_circle(below):
    spec = MonogramSpec("IIIII", Layout.ARC, SANS, size=10.0, arc_radius=40.0, arc_below=below,
                        letter_spacing=1.0, threads=(RED,) * 5)  # fmt: skip
    centres = [e.geometry.centroid for e in build_monogram(spec)]
    # All letters have the same distance from a common centre above or below.
    y = centres[2].y + (45.0 if not below else -45.0)
    distances = [c.distance(Point(centres[2].x, y)) for c in centres]
    assert distances == pytest.approx([45.0] * 5, abs=0.3)


@pytest.mark.parametrize("layout", [Layout.CLASSIC, Layout.ROUND, Layout.DIAMOND])
@pytest.mark.parametrize("text", ["", "A", "ABCD"])
def test_three_letter_layouts_reject_other_texts(layout, text):
    with pytest.raises(MonogramError):
        build_monogram(MonogramSpec(text, layout, SANS))


def test_other_impossible_requests():
    for spec in (
        MonogramSpec("  ", Layout.LINE, SANS),
        MonogramSpec("\u4e2d", Layout.LINE, SANS),
        MonogramSpec("A", Layout.LINE, "No such|Font"),
        MonogramSpec("A", Layout.LINE, SANS, size=0.0),
        MonogramSpec("A" * 60, Layout.ARC, SANS, size=20.0, arc_radius=20.0),
    ):
        with pytest.raises(MonogramError):
            build_monogram(spec)


def test_envelope_corners_meet():
    corner = np.array([0.0, 1.0])
    for cell in [*round_cells(30.0, 1.5), *diamond_cells(30.0, 28.0, 1.5)]:
        assert np.allclose(cell.top(corner), [cell.left(corner)[0], cell.right(corner)[0]])
        assert np.allclose(cell.bottom(corner), [cell.left(corner)[1], cell.right(corner)[1]])


# Frames ------------------------------------------------------------------------


CONTENTS = {
    "wide": box(-30, -10, 30, 10),
    "tall": box(-10, -30, 10, 30),
    "round": Point(0, 0).buffer(20),
}


@pytest.mark.parametrize("shape", [s for s in FrameShape if s is not FrameShape.NONE])
@pytest.mark.parametrize("name", CONTENTS)
def test_frames_enclose_the_content_at_a_distance(shape, name):
    content = CONTENTS[name]
    frame = make_frame(shape, content, padding=5.0, width=2.0)
    parts = [line.buffer(1.0) for line in frame.lines] + [frame.areas]
    band = shapely.union_all(parts)
    assert band.is_valid
    minimum = 4.9 if shape is not FrameShape.WREATH else 1.0
    assert band.distance(content) >= minimum
    assert shapely.convex_hull(band).contains(content)
    assert all(LineString(line).is_ring for line in frame.lines)


def test_no_frame():
    assert make_frame(FrameShape.NONE, box(0, 0, 1, 1), 5.0, 2.0).lines == ()


def test_frame_styles():
    spec = MonogramSpec("A", Layout.LINE, SANS, frame=FrameShape.CIRCLE)
    satin = build_monogram(spec)[-1]
    run = build_monogram(replace(spec, frame_style=FrameStyle.RUN))[-1]
    assert satin.settings.stitch_type is StitchType.SATIN
    assert run.settings.stitch_type is StitchType.RUN


# Stitches ----------------------------------------------------------------------


@pytest.mark.parametrize("info", bundled_fonts(), ids=lambda f: f.label)
def test_monograms_are_sewable_in_every_font(info):
    spec = MonogramSpec("NQR", Layout.CLASSIC, info.key, size=45.0)
    elements = build_monogram(spec)
    plan = Planner().plan(Document().add(elements))
    assert plan.flat.lengths.max() < 9.0
    for element in elements:
        runs = [s.run.points for s in plan if s.element_id == element.id]
        share, hole = coverage(element.geometry, runs)
        assert share > 0.95, element.name
        assert hole <= 1.5, element.name


def test_connected_scripts_are_sewn_in_one_go():
    word = build_monogram(MonogramSpec("lumen", Layout.LINE, "Pacifico|Regular", size=20.0))
    assert Planner().plan(Document().add(word)).stats.trims == 0


def test_wreath_needs_hardly_any_trims():
    spec = MonogramSpec("G", Layout.LINE, SANS, size=40.0, frame=FrameShape.WREATH)
    frame = build_monogram(spec)[-1]
    assert Planner().plan(Document().add([frame])).stats.trims <= 1


def test_small_letters_get_less_underlay():
    def underlay(height):
        spec = MonogramSpec("H", Layout.LINE, SANS, size=height)
        return build_monogram(spec)[0].settings.underlay

    assert (underlay(4.0), underlay(8.0), underlay(20.0)) == (0, 1, None)


@pytest.mark.parametrize("style", list(LetterStyle))
def test_letter_styles(style):
    spec = MonogramSpec("E", Layout.LINE, "Alfa Slab One|Regular", size=60.0, style=style)
    elements = build_monogram(spec)
    plan = Planner().plan(Document().add(elements))
    assert len(plan.flat) > 100
    if style is LetterStyle.APPLIQUE:
        assert [b.role for b in plan.colour_blocks] == [Role.PLACEMENT, Role.TACKDOWN, Role.COVER]
    if style is LetterStyle.AUTO:  # strokes of about 20 mm are too wide for satin
        assert elements[0].settings.stitch_type is StitchType.FILL_SATIN


# Recipes -----------------------------------------------------------------------


def test_recipe_round_trip_through_json():
    spec = MonogramSpec("XYZ", Layout.ROUND, SANS, 44.0, threads=(RED, BLUE), patch="#112233",
                        frame=FrameShape.HEART, frame_style=FrameStyle.RUN,
                        style=LetterStyle.APPLIQUE, letter_spacing=0.1)  # fmt: skip
    recipe = json.loads(json.dumps(spec_to_recipe(spec)))
    assert is_monogram(recipe)
    assert spec_from_recipe(recipe) == spec
    assert not is_monogram(None)
    assert not is_monogram({"type": "other"})


def test_result_is_reproducible():
    spec = MonogramSpec("ABC", Layout.ROUND, SANS)
    first, second = build_monogram(spec), build_monogram(spec)
    assert all(a.geometry.equals(b.geometry) for a, b in zip(first, second, strict=True))
    assert math.isfinite(first[0].geometry.area)
