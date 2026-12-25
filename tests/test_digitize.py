"""Stitch generators: coverage, stitch lengths, uninterrupted runs and sewing order."""

import math
from dataclasses import replace
from itertools import pairwise

import numpy as np
import pytest
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import (
    CoverStitch,
    ShapeElement,
    StitchSettings,
    StitchType,
    translation,
)
from vibe_embroidery.core.stitchplan import Lead, Role
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.digitize.fill import FillParams, best_angle, fill_polygon
from vibe_embroidery.digitize.network import sew_network
from vibe_embroidery.digitize.paths import path_length, run_stitches, smooth, triple
from vibe_embroidery.digitize.planner import Cancelled, Planner
from vibe_embroidery.digitize.quality import coverage, thread_area
from vibe_embroidery.digitize.satin import SatinParams, _clip, satin_polygon
from vibe_embroidery.digitize.strokes import EndKind, Stroke, decompose
from vibe_embroidery.digitize.ties import tie_in, tie_off

THREADS = {t.code: t for t in janome_chart()}


def star(radius, x=0.0, y=0.0):
    points = []
    for i in range(10):
        r = radius if i % 2 == 0 else 0.45 * radius
        angle = i * math.pi / 5 - math.pi / 2
        points.append((x + r * math.cos(angle), y + r * math.sin(angle)))
    return Polygon(points)


SHAPES = {
    "rectangle": box(0, 0, 40, 25),
    "ring": Point(0, 0).buffer(15).difference(Point(2, 1).buffer(7)),
    "two holes": box(-15, -10, 15, 10)
    .difference(box(-10, -5, -3, 5))
    .difference(Point(6, 0).buffer(4)),
    "star": star(14),
    "u": box(0, 0, 30, 30).difference(box(10, -1, 20, 20)),
    "comb": shapely.union_all([box(0, 0, 40, 6), *(box(x, 5, x + 4, 25) for x in (0, 12, 24, 36))]),
}

LETTERS = {
    "T": box(0, 0, 14, 3).union(box(5.5, 2, 8.5, 18)),
    "L": box(0, 0, 3, 18).union(box(0, 15, 11, 18)),
    "H": box(0, 0, 3, 18).union(box(10, 0, 13, 18)).union(box(2, 7.5, 11, 10.5)),
    "X": shapely.union_all(
        [affinity.rotate(box(-1.5, -10, 1.5, 10), a, origin=(0, 0)) for a in (30, -30)]
    ),
    "O": Point(0, 0).buffer(9).difference(Point(0, 0).buffer(6)),
}


def lengths(points):
    return np.hypot(*np.diff(points, axis=0).T)


# Running stitch ---------------------------------------------------------------


def test_run_stitches_keep_corners_and_length():
    points = run_stitches(np.array([[0, 0], [10, 0], [10, 7]]), 2.5)
    assert [10.0, 0.0] in points.tolist()
    assert lengths(points).max() <= 2.5 + 1e-9
    assert points[0].tolist() == [0, 0]
    assert points[-1].tolist() == [10, 7]


def test_run_stitches_follow_curves():
    circle = np.asarray(Point(0, 0).buffer(4, quad_segs=64).exterior.coords)
    points = run_stitches(circle, 3.0, tolerance=0.1)
    assert LineString(points).hausdorff_distance(LineString(circle)) <= 0.13


def test_smoothing_keeps_ends_and_closed_paths_closed():
    line = np.column_stack([np.linspace(0, 10, 50), np.random.default_rng(1).normal(0, 0.1, 50)])
    result = smooth(line, 4)
    assert np.allclose(result[[0, -1]], line[[0, -1]])
    ring = np.asarray(Point(0, 0).buffer(3).exterior.coords)
    closed = smooth(ring, 2, closed=True)
    assert np.allclose(closed[0], closed[-1])


def test_triple_stitch():
    assert triple(np.array([[0, 0], [1, 0], [2, 0]]))[:, 0].tolist() == [0, 1, 0, 1, 2, 1, 2]


# Fill --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SHAPES)
@pytest.mark.parametrize("angle", [0.0, 45.0, 100.0])
def test_fill_covers_the_shape(name, angle):
    shape = SHAPES[name]
    points = fill_polygon(shape, FillParams(angle=angle))
    share, hole = coverage(shape, [points])
    assert share > 0.985
    assert hole < 0.1
    # No thread outside the shape: ways between sections must not cross holes.
    assert thread_area([points]).difference(shape.buffer(0.65)).area < 0.3
    size = lengths(points)
    assert size.max() < 7.0
    assert size.min() >= 0.25


def test_fill_angle_is_counted_as_seen_on_screen():
    points = fill_polygon(box(0, 0, 40, 40), FillParams(angle=30.0, underlay=0))
    delta = np.diff(points, axis=0)
    delta = delta[np.hypot(*delta.T) > 3.5]
    angles = np.degrees(np.arctan2(-delta[:, 1], delta[:, 0])) % 180.0
    assert np.median(angles) == pytest.approx(30.0, abs=1.0)


def test_fill_density_follows_the_spacing():
    shape = box(0, 0, 40, 40)
    dense = fill_polygon(shape, FillParams(spacing=0.25, underlay=0))
    loose = fill_polygon(shape, FillParams(spacing=0.5, underlay=0))
    assert path_length(dense) / path_length(loose) == pytest.approx(2.0, rel=0.05)
    assert path_length(dense) == pytest.approx(40 * 40 / 0.25, rel=0.05)


def test_fill_respects_start_and_end():
    points = fill_polygon(SHAPES["rectangle"], FillParams(angle=0.0), (0.0, 0.0), (40.0, 25.0))
    assert math.dist(points[0], (0, 0)) < 3.0
    assert math.dist(points[-1], (40, 25)) < 3.0


def test_best_angle_avoids_splitting_a_comb():
    # Rows along the teeth would need one section per tooth.
    assert best_angle(SHAPES["comb"]) != 0.0


@pytest.mark.parametrize("shape", [box(0, 0, 0.1, 0.1), Polygon(), box(0, 0, 1, 1)])
def test_tiny_shapes_do_not_fail(shape):
    fill_polygon(shape, FillParams())
    satin_polygon(shape, SatinParams())


# Satin --------------------------------------------------------------------------


@pytest.mark.parametrize("name", LETTERS)
@pytest.mark.parametrize("underlay", [0, 2, 3])
def test_satin_covers_letters_in_one_run(name, underlay):
    shape = LETTERS[name]
    runs = satin_polygon(shape, SatinParams(underlay=underlay))
    assert len(runs) == 1
    share, hole = coverage(shape, runs)
    assert share > 0.985
    assert hole < 0.1
    assert thread_area(runs).difference(shape.buffer(0.65)).area < 0.3
    assert lengths(runs[0]).max() < 7.0


def test_crossing_strokes_are_split_like_handwriting():
    parts = decompose(LETTERS["T"])
    assert len(parts.strokes) == 2
    assert len(parts.cuts) == 1
    bar = parts.strokes[parts.cuts[0].parent]
    stem = parts.strokes[parts.cuts[0].child]
    assert np.ptp(bar.line[:, 0]) > 10 > np.ptp(bar.line[:, 1])
    assert np.ptp(stem.line[:, 1]) > 10 > np.ptp(stem.line[:, 0])


def test_ring_is_one_closed_stroke():
    parts = decompose(LETTERS["O"])
    assert len(parts.strokes) == 1
    assert parts.strokes[0].closed


def test_thin_lines_are_widened():
    runs = satin_polygon(box(0, 0, 20, 0.4), SatinParams(min_width=1.0, pull=0.0, underlay=0))
    points = np.concatenate(runs)
    assert np.ptp(points[:, 1]) == pytest.approx(1.0, abs=0.05)


def test_crossing_outline_does_not_stop_the_satin():
    # The samples on both sides of a needle-thin tip can cross each other.
    crossing = Polygon([(3, -3), (-1, 3), (-11, 2), (-6, -4), (-3, 11)])
    assert not crossing.is_valid
    y = np.arange(-14, 14, 0.4)
    centre, across = np.column_stack([np.zeros(len(y)), y]), np.tile([1.0, 0.0], (len(y), 1))
    stroke = Stroke(centre, (EndKind.FREE, EndKind.FREE), crossing, 4.0)
    for side in _clip(centre, across, stroke, np.full(len(y), np.inf)):
        assert np.isfinite(side).all()


def test_wide_satin_is_split():
    runs = satin_polygon(box(0, 0, 40, 12), SatinParams(max_width=6.0, underlay=0))
    assert lengths(np.concatenate(runs)).max() < 6.5


# Networks and ties ----------------------------------------------------------------


@pytest.mark.parametrize("passes", [1, 2, 3])
def test_network_sews_every_line_without_interruption(passes):
    corners = [(0, 0), (20, 0), (20, 20), (0, 20)]
    lines = [np.array([corners[i], corners[(i + 1) % 4]]) for i in range(4)]
    lines += [np.array([corners[0], corners[2]]), np.array([corners[1], (30, -10)])]
    runs = sew_network(lines, 2.5, passes)
    assert len(runs) == 1
    sewn = LineString(runs[0]).buffer(0.05)
    assert all(LineString(line).within(sewn) for line in lines)


def test_network_starts_at_the_nearest_group():
    lines = [np.array([[0, 0], [5, 0]]), np.array([[50, 0], [55, 0]])]
    runs = sew_network(lines, 2.5, 1, start=(56, 0))
    assert len(runs) == 2
    assert runs[0][0].tolist() == [55, 0]


def test_ties_start_and_end_in_the_same_place():
    line = np.array([[0.0, 0.0], [3.0, 0.0], [6.0, 0.0]])
    first, last = tie_in(line), tie_off(line)
    assert first[0].tolist() == [0, 0]
    assert last[-1].tolist() == [6, 0]
    assert len(first) == len(last) == len(line) + 3


# Planner ------------------------------------------------------------------------


def shape(geometry, code="225", kind=StitchType.FILL, **settings):
    return ShapeElement(geometry, THREADS[code], StitchSettings(kind, **settings))


@pytest.mark.parametrize("kind", [k for k in StitchType if k is not StitchType.APPLIQUE])
def test_every_stitch_type_produces_a_valid_plan(kind):
    elements = [shape(star(12), kind=kind), shape(LineString([(30, 0), (50, 5)]), kind=kind)]
    plan = Planner().plan(Document().add(elements))
    assert len(plan.flat) > 10
    assert plan.flat.lengths.max() < 8.0
    assert {s.element_id for s in plan} == {e.id for e in elements}


def test_planner_reuses_unchanged_elements():
    document = Document().add([shape(star(10)), shape(star(10, 40, 0), "207")])
    planner = Planner()
    before = planner.plan(document)
    changed = document.transform([document.elements[1].id], translation(5, 0))
    after = planner.plan(changed)
    assert before.steps[0].run.points.tolist() == after.steps[0].run.points.tolist()
    assert planner._cache[document.elements[0].id].element is document.elements[0]


def test_thread_is_cut_between_distant_elements_only():
    near = Document().add([shape(box(0, 0, 10, 10)), shape(box(10, 0, 20, 10))])
    far = Document().add([shape(box(0, 0, 10, 10)), shape(box(60, 0, 70, 10))])
    assert Planner().plan(near).steps[1].run.lead is not Lead.TRIM
    assert Planner().plan(far).steps[1].run.lead is Lead.TRIM


def test_invisible_elements_are_skipped():
    hidden = replace(shape(star(10)), visible=False)
    assert len(Planner().plan(Document().add([hidden]))) == 0


def test_planning_can_be_cancelled():
    with pytest.raises(Cancelled):
        Planner().plan(Document().add([shape(star(10))]), cancelled=lambda: True)


# Applique -----------------------------------------------------------------------


@pytest.mark.parametrize("cover", list(CoverStitch))
def test_applique_has_three_steps_with_a_stop_after_each(cover):
    piece = shape(box(0, 0, 50, 40), "225", StitchType.APPLIQUE, cover=cover)
    plan = Planner().plan(Document().add([piece]))
    blocks = plan.colour_blocks
    assert [b.role for b in blocks] == [Role.PLACEMENT, Role.TACKDOWN, Role.COVER]
    assert blocks[-1].thread == THREADS["225"]
    # The machine only stops if the colour really changes.
    assert all(not a.thread.same_colour(b.thread) for a, b in pairwise(blocks))


@pytest.mark.parametrize("code", ["207", "225", "226", "204", "002"])
def test_consecutive_appliques_never_share_a_colour(code):
    pieces = [shape(box(x, 0, x + 40, 40), code, StitchType.APPLIQUE) for x in (0, 60, 120)]
    blocks = Planner().plan(Document().add(pieces)).colour_blocks
    assert len(blocks) == 9


def cover_length(plan, element, area):
    lines = [
        LineString(s.run.points) for s in plan
        if s.element_id == element.id and s.role is Role.COVER
    ]  # fmt: skip
    return sum(line.intersection(area).length for line in lines)


def test_only_the_cover_stitch_is_omitted_under_an_upper_piece():
    lower = shape(box(0, 0, 60, 60), "225", StitchType.APPLIQUE)
    upper = shape(box(30, 30, 90, 90), "207", StitchType.APPLIQUE)
    below = box(34, 34, 86, 86)  # well under the upper piece
    plan = Planner().plan(Document().add([lower, upper]))
    assert cover_length(plan, lower, below) == 0.0
    placement = [s for s in plan if s.element_id == lower.id and s.role is Role.PLACEMENT]
    assert LineString(placement[0].run.points).intersects(below)
    # Without the upper piece the cover stitch goes all the way round.
    alone = Planner().plan(Document().add([lower]))
    assert cover_length(alone, lower, below) > 100.0


def test_reordering_appliques_changes_the_hidden_edge():
    lower = shape(box(0, 0, 60, 60), "225", StitchType.APPLIQUE)
    upper = shape(box(30, 30, 90, 90), "207", StitchType.APPLIQUE)
    document = Document().add([lower, upper])
    planner = Planner()
    planner.plan(document)
    swapped = planner.plan(document.reorder([upper.id, lower.id]))
    assert cover_length(swapped, lower, box(58, 34, 62, 56)) > 0.0
    assert cover_length(swapped, upper, box(28, 34, 32, 56)) == 0.0


def test_tiny_differences_never_cause_long_stitches(rng):
    """Systems round differently, which can change the way through a shape."""
    outline = np.asarray(star(12).exterior.coords)[:-1]
    for _ in range(12):
        shaken = Polygon(outline + rng.normal(0.0, 1e-4, outline.shape))
        for run in satin_polygon(shaken, SatinParams()):
            assert np.hypot(*np.diff(run, axis=0).T).max() <= 1.08 * SatinParams().max_width


def test_fabric_that_is_cut_already_needs_only_one_stop():
    piece = shape(box(-20, -20, 20, 20), kind=StitchType.APPLIQUE, trim_in_place=False)
    plan = Planner().plan(Document().add([piece]))
    placement, cover = plan.colour_blocks
    assert (placement.role, cover.role) == (Role.PLACEMENT, Role.COVER)
    assert not placement.thread.same_colour(cover.thread)
    # The tack-down line is still there, but sewn in the colour of the border.
    assert cover.last_step > cover.first_step
    tackdown = plan.steps[cover.first_step].run.points
    assert np.abs(tackdown).max() == pytest.approx(19.2, abs=0.3)
