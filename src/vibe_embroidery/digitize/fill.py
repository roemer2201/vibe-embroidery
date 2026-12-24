"""Tatami fill: rows of stitches with offset needle penetrations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon

from vibe_embroidery.digitize.paths import EMPTY, dedupe, drop_short, run_stitches
from vibe_embroidery.digitize.rowfield import ABOVE, BELOW, RowField

Point = tuple[float, float]

# Neighbouring rows are offset by these fractions of the stitch length. The order avoids
# the diagonal lines that a steady progression (0, 1/4, 2/4, 3/4) would draw.
_STAGGER = (0.0, 0.5, 0.25, 0.75)
# Needle penetrations keep this distance from the ends of a row, mm.
_MIN_END = 1.0
# Travelling stitches stay this far inside the area, so that the cover hides them, mm.
_TRAVEL_INSET = 0.7
_TRAVEL_LENGTH = 3.0


@dataclass(frozen=True)
class FillParams:
    """Parameters of a tatami fill, all lengths in millimetres."""

    spacing: float = 0.25
    length: float = 4.0
    angle: float = 45.0  # degrees, counter-clockwise on screen
    pull: float = 0.2  # rows are extended by this on both sides
    underlay: int = 2  # 0 = none, 1 = cross rows, 2 = outline and cross rows, 3 = two crossings
    underlay_inset: float = 0.6


def fill_polygon(
    polygon: Polygon,
    params: FillParams,
    start: Point | None = None,
    end: Point | None = None,
) -> np.ndarray:
    """Fill one connected area with a single uninterrupted run of stitches.

    ``start`` and ``end`` are hints: the run begins and finishes as close to them as the
    sewing order allows.
    """
    if polygon.is_empty or polygon.area < 0.05:
        return EMPTY
    parts: list[np.ndarray] = []
    # The thread arrives from outside; begin at the closest place within the area.
    position = None if start is None else _closest_inside(polygon, start)

    def add(points: np.ndarray) -> None:
        nonlocal position
        if len(points):
            parts.append(points)
            position = (float(points[-1][0]), float(points[-1][1]))

    # A thin underlay costs nothing; under tiny shapes it only adds bulk.
    inside = polygon.buffer(-params.underlay_inset, join_style="mitre")
    if params.underlay > 0 and inside.area > 3.0:
        for part in sorted(_polygons(inside), key=lambda p: -p.area):
            if part.area < 1.5:
                continue
            if params.underlay >= 2:
                add(_outline_underlay(polygon, part, position))
            for turn in (90.0,) if params.underlay < 3 else (45.0, -45.0):
                spacing = params.spacing * (3.0 if params.underlay < 3 else 6.0)
                add(
                    _rows(
                        part, polygon, spacing, min(params.length, 3.5), params.angle + turn, 0.0,
                        position, None,
                    )
                )  # fmt: skip
    add(
        _rows(
            polygon, polygon, params.spacing, params.length, params.angle, params.pull,
            position, end,
        )
    )  # fmt: skip
    return drop_short(np.concatenate(parts), 0.3) if parts else EMPTY


def best_angle(polygon: Polygon, preferred: float = 45.0) -> float:
    """The row angle that cuts the area into the fewest sections."""
    size = math.sqrt(polygon.area)
    simple = polygon.simplify(0.1)
    if simple.is_empty or simple.geom_type != "Polygon":
        return preferred
    best = (math.inf, preferred)
    for turn in (0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75, 90):
        angle = (preferred + turn) % 180.0
        field = RowField(_rotated(simple, angle), max(0.5, size / 40.0))
        # Small sections hardly show; weigh them by the number of their rows.
        sections = sum(min(1.0, len(c.left) / 4.0) for c in field.cells)
        score = sections + abs(turn) / 90.0
        if score < best[0]:
            best = (score, angle)
    return best[1]


def _closest_inside(polygon: Polygon, point: Point) -> Point:
    inner = polygon.buffer(-0.5)
    target = inner if not inner.is_empty else polygon
    nearest = shapely.get_point(shapely.shortest_line(target, shapely.Point(point)), 0)
    return nearest.x, nearest.y


def _polygons(geometry: shapely.Geometry) -> list[Polygon]:
    return [g for g in shapely.get_parts(geometry) if g.geom_type == "Polygon" and not g.is_empty]


def _rotated(polygon: Polygon, angle: float) -> Polygon:
    """Turn the area so that rows of the given angle become horizontal."""
    return affinity.rotate(polygon, angle, origin=(0, 0))


def _turn(points: np.ndarray, angle: float) -> np.ndarray:
    r = math.radians(angle)
    c, s = math.cos(r), math.sin(r)
    return points @ np.array([[c, s], [-s, c]])


def _outline_underlay(polygon: Polygon, inset: Polygon, position: Point | None) -> np.ndarray:
    """A running stitch along all outlines, connected inside the area."""
    parts: list[np.ndarray] = []
    field = None
    for ring in (inset.exterior, *inset.interiors):
        coords = np.asarray(ring.coords)[:, :2]
        if len(coords) < 4 or ring.length < 4.0:
            continue
        if position is not None:
            nearest = int(np.argmin(np.hypot(*(coords[:-1] - position).T)))
            coords = np.vstack([coords[nearest:-1], coords[: nearest + 1]])
            first = (float(coords[0][0]), float(coords[0][1]))
            if parts or math.dist(position, first) > 0.5:
                field = field or RowField(polygon, 0.5)
                parts.append(_travel(field, position, first, set()))
        parts.append(run_stitches(coords, 2.5))
        position = (float(coords[-1][0]), float(coords[-1][1]))
    return dedupe(np.concatenate(parts), 0.05) if parts else EMPTY


def _travel(field: RowField, start: Point, target: Point, closed: set[int]) -> np.ndarray:
    path = field.path(start, target, field.locate(*start), field.locate(*target), closed, 0.7)
    return run_stitches(path, _TRAVEL_LENGTH, tolerance=0.3)


def _rows(
    area: Polygon,
    surrounding: Polygon,
    spacing: float,
    length: float,
    angle: float,
    pull: float,
    start: Point | None,
    end: Point | None,
) -> np.ndarray:
    """Sew the rows of one layer, including the hidden ways between its sections."""
    field = RowField(_rotated(area, angle), spacing)
    if not field.cells:
        return EMPTY
    turned_start = None if start is None else tuple(_turn(np.array([start]), angle)[0].tolist())
    if end is None:
        root, exit_side, exit_x = _default_exit(field, turned_start)
    else:
        x, y = _turn(np.array([end]), angle)[0].tolist()
        root, row = field.locate(x, y)
        cell = field.cells[root]
        exit_side = ABOVE if row - cell.first < cell.last - row else BELOW
        exit_x = x

    parts: list[np.ndarray] = []
    closed: set[int] = set()
    position: Point | None = turned_start
    place: tuple[int, int] | None = None
    if turned_start is not None:
        place = field.locate(*turned_start)
    for number, side, portal_x in field.sewing_order(root, exit_side):
        cell = field.cells[number]
        rows = range(cell.first, cell.last + 1)
        if side == ABOVE:
            rows = rows[::-1]
        goal_x = exit_x if portal_x is None else portal_x
        points = _cell_stitches(field, number, rows, length, pull, goal_x)
        first = (float(points[0][0]), float(points[0][1]))
        if position is not None and place is not None:
            path = field.path(position, first, place, (number, rows[0]), closed, _TRAVEL_INSET)
            stitches = run_stitches(path, _TRAVEL_LENGTH, tolerance=0.3)
            parts.append(stitches[:-1] if len(stitches) > 1 else stitches)
        parts.append(points)
        closed.add(number)
        position = (float(points[-1][0]), float(points[-1][1]))
        place = (number, rows[-1])
    return _turn(np.concatenate(parts), -angle)


def _default_exit(field: RowField, start: Point | None) -> tuple[int, int, float]:
    """Without a wish for the end, finish in the largest section, away from the start."""
    root = max(range(len(field.cells)), key=lambda i: len(field.cells[i].left))
    cell = field.cells[root]
    side = BELOW
    if start is not None and start[1] > field.y((cell.first + cell.last) // 2):
        side = ABOVE
    left, right = cell.interval(cell.edge_row(side))
    return root, side, (left + right) / 2.0


def _cell_stitches(
    field: RowField, number: int, rows: range, length: float, pull: float, goal_x: float
) -> np.ndarray:
    """Back and forth through one section, finishing as close to ``goal_x`` as possible."""
    cell = field.cells[number]
    left, right = cell.interval(rows[-1])
    finish_right = abs(right - goal_x) < abs(left - goal_x)
    # The direction alternates, so the last row determines the first one.
    to_right = finish_right if len(rows) % 2 else not finish_right
    lines: list[list[tuple[float, float]]] = []
    for row in rows:
        left, right = cell.interval(row)
        left, right = left - pull, right + pull
        y = field.y(row)
        shift = _STAGGER[row % len(_STAGGER)] * length
        margin = min(_MIN_END, length / 3.0)
        first = math.ceil((left + margin - shift) / length)
        last = math.floor((right - margin - shift) / length)
        line = [(left, y)]
        line.extend((shift + i * length, y) for i in range(first, last + 1))
        line.append((right, y))
        if not to_right:
            line.reverse()
        lines.append(line)
        to_right = not to_right
    # Two rows meet at each turn. One penetration there is enough: keep the outer one.
    for current, following in pairwise(lines):
        (x1, y1), (x2, y2) = current[-1], following[0]
        if math.hypot(x2 - x1, y2 - y1) > 2.4 * field.spacing:
            continue
        ends_right = current[-1][0] >= current[0][0]
        if (x1 >= x2) == ends_right:
            following.pop(0)
        else:
            current.pop()
    return _split_long(np.array([p for line in lines for p in line]), 1.4 * length)


def _split_long(points: np.ndarray, limit: float) -> np.ndarray:
    """Divide stitches that became too long at the turns.

    Where the area widens suddenly, the way to the next row follows its edge.
    """
    size = np.hypot(*np.diff(points, axis=0).T)
    result = [points[:1]]
    for i, length in enumerate(size.tolist()):
        if length > limit:
            steps = np.linspace(0.0, 1.0, math.ceil(length / limit) + 1)[1:, None]
            result.append(points[i] + steps * (points[i + 1] - points[i]))
        else:
            result.append(points[i + 1 : i + 2])
    return np.concatenate(result)
