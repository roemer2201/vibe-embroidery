"""Checks before sewing, cutting templates and cropping."""

import re

import numpy as np
import pytest
from PIL import Image
from shapely.geometry import Point, Polygon, box

from vibe_embroidery.core.checks import Severity, check_plan, density_map
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import ShapeElement, StitchElement, StitchSettings, StitchType
from vibe_embroidery.core.project_io import load_project, save_project
from vibe_embroidery.core.stitchplan import StitchPlan, StitchRun
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats.cutting import cutting_template
from vibe_embroidery.imaging.loader import Picture, crop_margins

THREAD = janome_chart()[9]


def codes(document):
    plan = Planner().plan(document)
    return {issue.code: issue for issue in check_plan(plan, document)}


def stitches(points):
    return StitchElement((StitchRun(np.array(points, dtype=float)),), THREAD)


def shape(geometry, kind=StitchType.FILL):
    return ShapeElement(geometry, THREAD, StitchSettings(kind), "piece")


def test_ordinary_design_has_no_issues():
    assert codes(Document(hoop_id="SQ20b").add([shape(box(0, 0, 40, 40))])) == {}


def test_empty_design():
    assert [i.code for i in check_plan(StitchPlan(), Document())] == ["empty"]


def test_hoop_too_small_suggests_another_one():
    found = codes(Document(hoop_id="SQ14b").add([shape(box(0, 0, 150, 20))]))
    assert found["hoop"].severity is Severity.ERROR
    assert re.search(r"\(15[0-2]\.\d x 2[0-2]\.\d mm\)", found["hoop"].message)
    assert "ASQ18b" in found["hoop_other"].message


@pytest.mark.parametrize(("left", "width"), [(0, 200.1), (0.02, 200.04)])
def test_message_shows_the_size_that_does_not_fit(left, width):
    # The second design is only 200.1 mm wide in the file, after rounding its stitches.
    found = codes(Document(hoop_id="SQ20b").add([stitches([[left, 0], [left + width, 139.9]])]))
    assert "The design (200.1 x 139.9 mm) does not fit" in found["hoop"].message


@pytest.mark.parametrize(("width", "fits"), [(182.8, True), (182.9, True), (183.1, False)])
def test_own_hoop_takes_a_design_of_the_same_size(width, fits):
    # An odd number of units cannot be centred exactly, which is no reason for an error.
    document = Document(hoop_id="custom:182.9x182.9").add([stitches([[0, 0], [width, 100]])])
    assert ("hoop" not in codes(document)) == fits


def test_stitch_lengths():
    found = codes(Document().add([stitches([[0, 0], [3, 0], [13, 0], [28, 0]])]))
    assert found["long"].values["count"] == 1
    assert found["very_long"].position == (28.0, 0.0)
    tiny = [[0.1 * i, 0.0] for i in range(50)]
    assert "short" in codes(Document().add([stitches(tiny)]))


def test_piled_up_layers_are_reported():
    layers = [shape(box(0, 0, 20, 20)) for _ in range(5)]
    # Three layers are common in designs that are sold for these machines.
    assert "dense" not in codes(Document().add(layers[:3]))
    assert "dense" in codes(Document().add(layers))


def test_density_map_contains_the_whole_thread():
    plan = Planner().plan(Document().add([shape(Point(0, 0).buffer(10))]))
    density, _ = density_map(plan)
    assert density.sum() == pytest.approx(plan.flat.lengths.sum())


def test_applique_hints():
    found = codes(Document().add([shape(box(0, 0, 60, 60), StitchType.APPLIQUE)]))
    assert set(found) == {"applique_stops"}
    narrow = codes(Document().add([shape(box(0, 0, 60, 5), StitchType.APPLIQUE)]))
    assert narrow["applique_small"].severity is Severity.WARNING


def test_too_many_stitches():
    points = np.column_stack([np.arange(200_001) % 50, np.zeros(200_001)])
    assert "stitches" in codes(Document().add([stitches(points)]))


def test_cutting_template_has_the_original_size():
    piece = shape(box(-20, -10, 20, 10).difference(Point(0, 0).buffer(3)), StitchType.APPLIQUE)
    drawing = cutting_template([piece, piece])
    width = float(re.search(r'width="([\d.]+)mm"', drawing).group(1))
    view = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', drawing)
    assert width == float(view.group(1)) == 60.0
    paths = re.findall(r' d="([^"]+)"', drawing)
    assert len(paths) == 2
    assert paths[0].count("M") == 2  # outline and hole
    numbers = np.array(
        [[float(v) for v in p.split(",")] for p in re.findall(r"[-\d.]+,[-\d.]+", paths[0])]
    )
    assert np.ptp(numbers, axis=0) == pytest.approx([40.0, 20.0])


def test_cutting_template_can_be_mirrored():
    piece = shape(box(0, 0, 40, 10).union(box(0, 0, 10, 30)), StitchType.APPLIQUE)
    assert cutting_template([piece]) != cutting_template([piece], mirrored=True)


def test_collapsed_outline_does_not_spoil_the_cutting_template(tmp_path):
    # Rounding in early projects can leave an entire piece on a single line.
    collapsed = shape(Polygon([(0, 0), (1, 0), (2, 0)]), StitchType.APPLIQUE)
    good = shape(box(10, 10, 40, 30), StitchType.APPLIQUE)
    project = tmp_path / "rounded.vemb"
    save_project(Document().add([collapsed, good]), project)
    document = load_project(project)
    first, second = document.elements
    assert first.geometry.is_empty
    assert cutting_template([first, second]) == cutting_template([good])
    assert not first.is_applique
    assert codes(document)["empty_shape"].severity is Severity.WARNING


@pytest.mark.parametrize("background", [(255, 255, 255, 255), (0, 0, 0, 0)])
def test_empty_margins_are_cropped(background):
    image = Image.new("RGBA", (100, 80), background)
    image.paste((200, 0, 0, 255), (30, 20, 70, 50))
    cropped = crop_margins(Picture.from_image(image))
    assert (cropped.width, cropped.height) == (42, 32)


def test_pictures_without_uniform_border_stay_complete():
    gradient = np.tile(np.linspace(0, 255, 100, dtype=np.uint8), (50, 1))
    picture = Picture.from_image(Image.fromarray(gradient))
    assert crop_margins(picture) is picture
    blank = Picture.from_image(Image.new("RGB", (20, 20), "white"))
    assert crop_margins(blank) is blank
