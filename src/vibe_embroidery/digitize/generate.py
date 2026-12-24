"""Turn one design element into stitches."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.elements import ShapeElement, StitchSettings, StitchType
from vibe_embroidery.core.fabrics import Fabric
from vibe_embroidery.core.stitchplan import Role
from vibe_embroidery.digitize import applique
from vibe_embroidery.digitize.fill import FillParams, best_angle, fill_polygon
from vibe_embroidery.digitize.network import sew_network
from vibe_embroidery.digitize.quality import coverage, thread_area
from vibe_embroidery.digitize.satin import SatinParams, satin_polygon

XY = tuple[float, float]

# Satin that leaves more than this uncovered is replaced by a fill.
_MIN_COVERAGE = 0.955
_MAX_HOLE = 1.5
_MIN_REPAIRABLE = 0.85  # above this, only the gaps are filled


@dataclass(frozen=True)
class Section:
    """Runs with a common purpose. Appliques consist of several sections."""

    runs: tuple[np.ndarray, ...]
    role: Role = Role.NORMAL


def fill_params(settings: StitchSettings, fabric: Fabric, angle: float) -> FillParams:
    return FillParams(
        spacing=_or(settings.row_spacing, fabric.row_spacing),
        length=_or(settings.fill_length, fabric.fill_length),
        angle=angle,
        pull=_or(settings.pull_compensation, fabric.pull_compensation),
        underlay=fabric.underlay if settings.underlay is None else settings.underlay,
    )


def satin_params(settings: StitchSettings, fabric: Fabric) -> SatinParams:
    return SatinParams(
        spacing=_or(settings.satin_spacing, fabric.satin_spacing),
        pull=_or(settings.pull_compensation, fabric.pull_compensation),
        min_width=settings.min_width,
        max_width=settings.max_width,
        underlay=fabric.underlay if settings.underlay is None else settings.underlay,
    )


def _or(value: float | None, default: float) -> float:
    return default if value is None else value


def generate(
    element: ShapeElement,
    fabric: Fabric,
    start: XY | None = None,
    end: XY | None = None,
    above: applique.Above | None = None,
) -> tuple[Section, ...]:
    """Digitize a shape.

    ``start`` and ``end`` are hints where neighbouring elements lie. ``above`` tells an
    applique what will cover its edges later.
    """
    settings = element.settings
    if not element.geometry.is_valid:
        # Damaged outlines, e.g. from a project file, must not stop the whole design.
        element = replace(element, geometry=shapely.make_valid(element.geometry))
    if element.geometry.is_empty:
        return ()
    if element.is_applique:
        return _applique(element, fabric, start, above)
    if element.is_area:
        runs = _area(element.geometry, settings, fabric, start, end)
    else:
        runs = _lines(element.geometry, settings, fabric, start)
    usable = tuple(r for r in runs if len(r) > 1)
    return (Section(usable),) if usable else ()


def _polygons(geometry: BaseGeometry) -> list[Polygon]:
    return [p for p in shapely.get_parts(geometry) if isinstance(p, Polygon) and p.area > 0.02]


def _lines(
    geometry: BaseGeometry, settings: StitchSettings, fabric: Fabric, start: XY | None
) -> list[np.ndarray]:
    parts = [np.asarray(g.coords)[:, :2] for g in shapely.get_parts(geometry) if len(g.coords) > 1]
    if settings.stitch_type is StitchType.RUN:
        return sew_network(parts, settings.run_length, settings.run_passes, start)
    band = shapely.buffer(geometry, settings.line_width / 2.0)
    return _each(
        _polygons(band), start, lambda p, s: satin_polygon(p, satin_params(settings, fabric), s)
    )


def _area(
    geometry: BaseGeometry,
    settings: StitchSettings,
    fabric: Fabric,
    start: XY | None,
    end: XY | None,
) -> list[np.ndarray]:
    kind = settings.stitch_type
    polygons = _polygons(geometry)
    if not polygons:
        return []
    if kind is StitchType.RUN:
        lines = applique.outlines(geometry)
        return sew_network(lines, settings.run_length, settings.run_passes, start)

    angle = settings.fill_angle
    if angle is None and kind is not StitchType.BORDER:
        angle = best_angle(max(polygons, key=lambda p: p.area))
    filling = fill_params(settings, fabric, angle or 0.0)
    satin = satin_params(settings, fabric)

    if kind is StitchType.FILL:
        return _each(polygons, start, lambda p, s: [fill_polygon(p, filling, s, end)])
    if kind is StitchType.SATIN:
        return _each(polygons, start, lambda p, s: satin_or_fill(p, satin, filling, s, end))

    width = settings.line_width
    runs: list[np.ndarray] = []
    if kind is StitchType.FILL_SATIN:
        # The rows end below the middle of the border.
        inner = _polygons(geometry.buffer(-width / 2.0))
        runs = _each(inner, start, lambda p, s: [fill_polygon(p, filling, s, None)])
        start = _last(runs) or start
    ring = geometry.difference(geometry.buffer(-width))
    return runs + _each(
        _polygons(ring), start, lambda p, s: satin_or_fill(p, satin, filling, s, end)
    )


def satin_or_fill(
    polygon: Polygon,
    satin: SatinParams,
    filling: FillParams,
    start: XY | None,
    end: XY | None,
) -> list[np.ndarray]:
    """Satin where it covers the shape well, otherwise rows of stitches."""
    runs = satin_polygon(polygon, satin, start, end)
    if runs and satin.spacing > 0.7:
        return runs  # deliberately open, there is no coverage to judge
    if runs:
        share, hole = coverage(polygon, runs)
        if share >= _MIN_COVERAGE and hole <= _MAX_HOLE:
            return runs
        if share >= _MIN_REPAIRABLE:
            repaired = _patches(polygon, runs, filling, start) + runs
            share, hole = coverage(polygon, repaired)
            if share >= _MIN_COVERAGE and hole <= _MAX_HOLE:
                return repaired
    params = replace(filling, angle=best_angle(polygon))
    return [fill_polygon(polygon, params, start, end)]


def _patches(
    polygon: Polygon, runs: list[np.ndarray], filling: FillParams, start: XY | None
) -> list[np.ndarray]:
    """Rows of stitches for places that the satin columns leave open.

    They are sewn first, so that the satin covers their edges.
    """
    missing = polygon.buffer(-0.1).difference(thread_area(runs))
    result = []
    for hole in _polygons(missing.buffer(-0.2).buffer(0.2)):
        if hole.area < 0.8:
            continue
        for part in _polygons(hole.buffer(0.8).intersection(polygon)):
            params = replace(filling, angle=best_angle(part), underlay=0)
            result.append(fill_polygon(part, params, start, None))
            start = _last(result) or start
    return result


def _each(
    polygons: list[Polygon],
    start: XY | None,
    sew: Callable[[Polygon, XY | None], list[np.ndarray]],
) -> list[np.ndarray]:
    """Sew several areas, always continuing with the closest one."""
    remaining = list(polygons)
    position = start
    runs: list[np.ndarray] = []
    while remaining:
        if position is None:
            index = min(
                range(len(remaining)),
                key=lambda i: (remaining[i].bounds[0], remaining[i].bounds[1]),
            )
        else:
            point = shapely.Point(position)
            index = int(np.argmin([p.distance(point) for p in remaining]))
        produced = [r for r in sew(remaining.pop(index), position) if len(r) > 1]
        runs.extend(produced)
        position = _last(produced) or position
    return runs


def _last(runs: list[np.ndarray]) -> XY | None:
    if not runs:
        return None
    x, y = runs[-1][-1].tolist()
    return x, y


def _applique(
    element: ShapeElement, fabric: Fabric, start: XY | None, above: applique.Above | None
) -> tuple[Section, ...]:
    area = element.geometry
    placement = applique.placement_line(area, start)
    tackdown = applique.tackdown_line(area, _last(placement) or start)
    cover = applique.cover_stitches(
        area, above, element.settings, satin_params(element.settings, fabric),
        _last(tackdown) or start,
    )  # fmt: skip
    sections = (
        Section(tuple(placement), Role.PLACEMENT),
        Section(tuple(tackdown), Role.TACKDOWN),
        Section(tuple(r for r in cover if len(r) > 1), Role.COVER),
    )
    return tuple(s for s in sections if s.runs)


def nearest_point(geometry: BaseGeometry, other: BaseGeometry) -> XY:
    """The point of ``geometry`` that is closest to ``other``."""
    if geometry.distance(other) == 0.0:
        shared = geometry.intersection(other).representative_point()
        return shared.x, shared.y
    point = shapely.get_point(shapely.shortest_line(geometry, other), 0)
    return point.x, point.y


def distance(a: np.ndarray, b: np.ndarray) -> float:
    return math.dist(a.tolist(), b.tolist())
