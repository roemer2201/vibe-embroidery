"""Satin stitch: columns of closely spaced stitches that follow a shape.

The strokes of a shape (see strokes.py) become columns of *rungs*: lines from edge to
edge across the stroke. The sewing order is chosen so that a connected shape needs no
jumps: a running stitch along the middle leads to the far end of each column and serves
as underlay; on its way it visits all strokes that end at the current one. The satin
stitches then cover everything on the way back.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from vibe_embroidery.core.elements import valid_outline
from vibe_embroidery.digitize.paths import (
    arc_lengths,
    drop_short,
    points_at,
    run_stitches,
    split_long,
)
from vibe_embroidery.digitize.strokes import (
    Cut,
    Decomposition,
    EndKind,
    Stroke,
    decompose,
    without_tiny_holes,
)

Point = tuple[float, float]

_STEP = 0.08  # distance between computed rungs, mm
_UNDERLAY_INSET = 0.45


@dataclass(frozen=True)
class SatinParams:
    """Parameters of satin columns, all lengths in millimetres."""

    spacing: float = 0.4  # between two penetrations on the same side
    pull: float = 0.2  # added on each side
    min_width: float = 1.0  # thinner strokes are widened
    max_width: float = 7.0  # longer stitches are split
    underlay: int = 2  # 0 = none, 1 = centre line, 2 = by width, 3 = heavy
    overlap: float = 0.5  # how far a stroke reaches under its neighbour


@dataclass
class Column:
    """Rungs along a stroke. ``at`` is the position along the centre line."""

    at: np.ndarray
    centre: np.ndarray
    left: np.ndarray
    right: np.ndarray
    advance: np.ndarray  # cumulated movement of the faster edge, for even density
    closed: bool

    @property
    def widths(self) -> np.ndarray:
        return np.hypot(*(self.left - self.right).T)

    def index(self, position: float) -> int:
        return int(np.argmin(np.abs(self.at - position)))


def satin_polygon(
    polygon: Polygon, params: SatinParams, start: Point | None = None, end: Point | None = None
) -> list[np.ndarray]:
    """Cover one connected area with satin columns.

    Normally the result is a single uninterrupted run. Strokes without a recognisable
    connection to the others become runs of their own.
    """
    polygon = without_tiny_holes(polygon)
    if polygon.is_empty or polygon.area < 0.05:
        return []
    parts = decompose(polygon) or _single_stroke(polygon)
    if parts is None:
        return []
    route = _Route(parts, params, polygon)
    runs = route.sew(start if start is not None else end)
    # Within a column, stitches are divided so that no line forms (see _split). The way
    # from one column to the next has no limit of its own.
    limit = 1.08 * params.max_width
    return [split_long(drop_short(run, 0.25), limit) for run in runs if len(run) > 1]


def _single_stroke(polygon: Polygon) -> Decomposition | None:
    """Dots and squares have no centre line; use their longer axis."""
    box = np.asarray(polygon.minimum_rotated_rectangle.exterior.coords)[:4]
    if len(box) < 4:
        return None
    sides = np.roll(box, -1, axis=0) - box
    sizes = np.hypot(sides[:, 0], sides[:, 1])
    if sizes[0] <= 1e-6 or sizes[1] <= 1e-6:
        return None
    longer = int(np.argmax(sizes[:2]))
    direction = sides[longer] / sizes[longer]
    if sizes[:2].max() < 1.15 * sizes[:2].min():
        direction = np.array([0.0, 1.0])  # round dots: horizontal stitches
    middle = np.array(polygon.centroid.coords[0])
    reach = float(sizes.max()) * 1.5
    axis = LineString([middle - reach * direction, middle + reach * direction])
    pieces = [
        g for g in shapely.get_parts(axis.intersection(polygon)) if g.geom_type == "LineString"
    ]
    if not pieces:
        return None
    line = np.asarray(max(pieces, key=lambda g: g.length).coords)
    stroke = Stroke(line, (EndKind.FREE, EndKind.FREE), polygon, float(sizes[:2].min()))
    return Decomposition([stroke], [])


# Rungs ----------------------------------------------------------------------


def _unit(vectors: np.ndarray) -> np.ndarray:
    size = np.hypot(vectors[..., 0], vectors[..., 1])
    return vectors / np.maximum(size, 1e-12)[..., None]


def _rotate(vectors: np.ndarray, angles: np.ndarray) -> np.ndarray:
    c, s = np.cos(angles), np.sin(angles)
    x, y = vectors[:, 0], vectors[:, 1]
    return np.column_stack([c * x - s * y, s * x + c * y])


def build_column(
    stroke: Stroke,
    params: SatinParams,
    extend: tuple[float, float] = (0.0, 0.0),
    outline: Polygon | None = None,
) -> Column | None:
    """Compute the rungs of a stroke.

    ``extend`` lengthens it at cut ends, but not beyond the ``outline`` of the shape.
    """
    line, closed = stroke.line, stroke.closed
    lengths = arc_lengths(line)
    total = float(lengths[-1])
    if total < 0.05 or stroke.area.is_empty:
        return None
    count = max(3, math.ceil(total / _STEP) + 1)
    at = np.linspace(0.0, total, count)
    centre = points_at(line, at)

    # Direction across the stroke: perpendicular to the smoothed centre line
    reach = min(max(0.35 * stroke.width, 0.15), 0.5 * total)
    if closed:
        ahead = points_at(line, (at + reach) % total)
        behind = points_at(line, (at - reach) % total)
    else:
        ahead = points_at(line, np.minimum(at + reach, total))
        behind = points_at(line, np.maximum(at - reach, 0.0))
    along = _unit(ahead - behind)
    across = np.column_stack([-along[:, 1], along[:, 0]])
    if not closed:
        across = _turn_towards_ends(across, at, total, stroke)

    left, right = _clip(centre, across, stroke, _largest_reach(at, total, stroke))
    left, right = _drop_strays(left, right, stroke.width)
    left, right = _untangle(left, right, across)
    if not closed:
        parts_l, parts_r, parts_c, parts_at = [left], [right], [centre], [at]
        for end in (0, 1):
            if extend[end] > 0.0:
                n = max(1, round(extend[end] / _STEP))
                i = 0 if end == 0 else -1
                outward = along[i] * (-1.0 if end == 0 else 1.0)
                shift = np.linspace(extend[end] / n, extend[end], n)
                shift = shift[::-1] if end == 0 else shift
                offsets = shift[:, None] * outward
                more_l, more_r, inside = _within(left[i] + offsets, right[i] + offsets, outline)
                where = 0 if end == 0 else len(parts_l)
                parts_l.insert(where, more_l)
                parts_r.insert(where, more_r)
                parts_c.insert(where, (centre[i] + offsets)[inside])
                parts_at.insert(where, (-shift if end == 0 else total + shift)[inside])
        left, right = np.concatenate(parts_l), np.concatenate(parts_r)
        centre, at = np.concatenate(parts_c), np.concatenate(parts_at)
    left, right = _adjust_width(left, right, at, params)
    advance = _advance(left, right)
    if advance[-1] <= 0:
        return None
    return Column(at, centre, left, right, advance, closed)


def _within(
    left: np.ndarray, right: np.ndarray, outline: Polygon | None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Shorten rungs to the outline. The mask tells which of them remain."""
    keep = np.ones(len(left), dtype=bool)
    if outline is None:
        return left, right, keep
    left, right = left.copy(), right.copy()
    for i, (a, b) in enumerate(zip(left, right, strict=True)):
        pieces = [
            g for g in shapely.get_parts(LineString([a, b]).intersection(outline))
            if g.geom_type == "LineString" and g.length > 0.2
        ]  # fmt: skip
        if not pieces:
            keep[i] = False
            continue
        ends = np.asarray(max(pieces, key=lambda g: g.length).coords)
        if (ends[0] - a) @ (b - a) > (ends[-1] - a) @ (b - a):
            ends = ends[::-1]
        left[i], right[i] = ends[0], ends[-1]
    return left[keep], right[keep], keep


def _turn_towards_ends(
    across: np.ndarray, at: np.ndarray, total: float, stroke: Stroke
) -> np.ndarray:
    """Turn the rungs gradually so that the outermost ones lie on slanted ends."""
    angles = np.zeros(len(at))
    for end in (0, 1):
        target = stroke.across[end]
        if target is None:
            continue
        base = across[0 if end == 0 else -1]
        if target @ base < 0:
            target = -target
        turn = math.atan2(base[0] * target[1] - base[1] * target[0], float(base @ target))
        turn = min(max(turn, -1.1), 1.1)
        zone = min(stroke.width * (0.6 + abs(math.tan(turn))), 0.6 * total)
        distance = at if end == 0 else total - at
        x = np.clip(1.0 - distance / max(zone, 1e-6), 0.0, 1.0)
        angles += turn * x * x * (3.0 - 2.0 * x)
    return _rotate(across, angles)


def _largest_reach(at: np.ndarray, total: float, stroke: Stroke) -> np.ndarray:
    """Limit for half the length of the rungs.

    Behind a cut, a stroke can only become wider gradually. Without this limit, rungs
    close to the cut may run along the edge of the neighbouring stroke.
    """
    limit = np.full(len(at), np.inf)
    for end in (0, 1):
        if stroke.kinds[end] is EndKind.CUT and stroke.cut_width[end] > 0.0:
            distance = at if end == 0 else total - at
            limit = np.minimum(limit, 0.55 * stroke.cut_width[end] + 0.05 + 0.8 * distance)
    return limit


def _clip(
    centre: np.ndarray, across: np.ndarray, stroke: Stroke, limit: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Extend each rung from the centre line to the edges of the stroke."""
    low_x, low_y, high_x, high_y = stroke.area.bounds
    reach = math.hypot(high_x - low_x, high_y - low_y) + 1.0
    ends = np.stack([centre - reach * across, centre + reach * across], axis=1)
    # The outline consists of closely spaced samples; most of them are redundant here.
    # Those on both sides of a needle-thin tip can cross each other.
    area = valid_outline(stroke.area.simplify(0.01))
    clipped = shapely.intersection(shapely.linestrings(ends), area)
    parts, owner = shapely.get_parts(clipped, return_index=True)
    lines = (shapely.get_type_id(parts) == 1) & ~shapely.is_empty(parts)
    parts, owner = parts[lines], owner[lines]
    low = np.full(len(centre), np.nan)
    high = np.full(len(centre), np.nan)
    if len(parts):
        first = shapely.get_coordinates(shapely.get_point(parts, 0))
        last = shapely.get_coordinates(shapely.get_point(parts, -1))
        t1 = ((first - centre[owner]) * across[owner]).sum(axis=1)
        t2 = ((last - centre[owner]) * across[owner]).sum(axis=1)
        t1, t2 = np.minimum(t1, t2), np.maximum(t1, t2)
        gap = np.maximum(np.maximum(t1, -t2), 0.0)
        order = np.lexsort((gap, owner))
        chosen, index = np.unique(owner[order], return_index=True)
        best = order[index]
        usable = gap[best] < 0.3 * stroke.width + 0.05
        low[chosen[usable]] = t1[best[usable]]
        high[chosen[usable]] = t2[best[usable]]
    missing = np.isnan(low)
    if missing.all():
        low[:], high[:] = -stroke.width / 2.0, stroke.width / 2.0
    elif missing.any():
        positions = np.arange(len(centre))
        low[missing] = np.interp(positions[missing], positions[~missing], low[~missing])
        high[missing] = np.interp(positions[missing], positions[~missing], high[~missing])
    low, high = np.maximum(low, -limit), np.minimum(high, limit)
    return centre + high[:, None] * across, centre + low[:, None] * across


def _drop_strays(
    left: np.ndarray, right: np.ndarray, width: float
) -> tuple[np.ndarray, np.ndarray]:
    """Replace rungs that reach into another part of the stroke.

    Near branches and tight bends, a rung may miss the opposite edge and run on into the
    next arm. Such a rung crosses many of its neighbours, which are clearly shorter.
    """
    count = len(left)
    size = np.hypot(*(left - right).T)
    blame = np.zeros(count, dtype=int)

    def side(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
        return (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])

    for gap in range(1, min(count, math.ceil(1.5 * width / _STEP) + 2)):
        a, b, c, d = left[:-gap], right[:-gap], left[gap:], right[gap:]
        crossing = (side(a, b, c) * side(a, b, d) < 0) & (side(c, d, a) * side(c, d, b) < 0)
        first, second = size[:-gap], size[gap:]
        blame[:-gap] += crossing & (first > 1.15 * second)
        blame[gap:] += crossing & (second > 1.15 * first)
    good = np.flatnonzero(blame < 3)
    if len(good) == count or len(good) < 2:
        return left, right
    index = np.arange(count)
    left = np.column_stack([np.interp(index, good, left[good, i]) for i in (0, 1)])
    right = np.column_stack([np.interp(index, good, right[good, i]) for i in (0, 1)])
    return left, right


def _untangle(
    left: np.ndarray, right: np.ndarray, across: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Stop an edge from running backwards, as it would on the inside of tight bends."""
    forward = np.column_stack([across[:, 1], -across[:, 0]])
    result = []
    for side in (left, right):
        points = side.copy()
        x, y = points[0]
        for i in range(1, len(points)):
            px, py = points[i]
            if (px - x) * forward[i, 0] + (py - y) * forward[i, 1] < 0.0:
                points[i] = (x, y)
            else:
                x, y = px, py
        result.append(points)
    return result[0], result[1]


def _adjust_width(
    left: np.ndarray, right: np.ndarray, at: np.ndarray, params: SatinParams
) -> tuple[np.ndarray, np.ndarray]:
    """Apply pull compensation and widen strokes that are too thin to sew."""
    span = left - right
    width = np.hypot(span[:, 0], span[:, 1])
    # Compare with the neighbourhood, so that tapered tips stay pointed.
    reach = max(1, round(1.5 / max(float(at[-1] - at[0]) / len(at), 1e-6)))
    padded = np.pad(width, reach, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * reach + 1)
    around = np.maximum(windows.max(axis=1), 1e-6)
    target = width * np.maximum(1.0, params.min_width / around)
    target = np.maximum(target, width + 2.0 * params.pull * np.minimum(1.0, width / 0.6))
    middle = (left + right) / 2.0
    direction = _unit(span)
    half = target[:, None] / 2.0
    return middle + half * direction, middle - half * direction


def _advance(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """Cumulated movement across the rungs of the edge that moves faster."""
    span = _unit(left - right)
    normal = np.column_stack([-span[:, 1], span[:, 0]])
    middle = (normal[1:] + normal[:-1]) / 2.0
    moved_left = np.abs((np.diff(left, axis=0) * middle).sum(axis=1))
    moved_right = np.abs((np.diff(right, axis=0) * middle).sum(axis=1))
    return np.concatenate([[0.0], np.cumsum(np.maximum(moved_left, moved_right))])


# Stitches --------------------------------------------------------------------


def _sample(column: Column, positions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    left = np.column_stack(
        [np.interp(positions, column.advance, column.left[:, i]) for i in (0, 1)]
    )
    right = np.column_stack(
        [np.interp(positions, column.advance, column.right[:, i]) for i in (0, 1)]
    )
    return left, right


def _satin(
    column: Column, first: int, last: int, params: SatinParams, near: np.ndarray | None
) -> np.ndarray:
    """Satin stitches from rung ``first`` to rung ``last`` (in either direction)."""
    begin, finish = float(column.advance[first]), float(column.advance[last])
    distance = abs(finish - begin)
    count = max(1, round(distance / (params.spacing / 2.0)))
    left, right = _sample(column, np.linspace(begin, finish, count + 1))
    start_left = True
    if near is not None:
        start_left = math.dist(near, left[0]) <= math.dist(near, right[0])
    left, right = _shorten_inside(left, right, params.spacing)
    points: list[np.ndarray] = []
    previous: np.ndarray | None = None
    for i in range(count + 1):
        on_left = (i % 2 == 0) == start_left
        target = left[i] if on_left else right[i]
        if previous is not None:
            points.extend(_split(previous, target, params.max_width, i))
        points.append(target)
        previous = target
    return np.array(points)


def _shorten_inside(
    left: np.ndarray, right: np.ndarray, spacing: float
) -> tuple[np.ndarray, np.ndarray]:
    """Pull every other stitch back where one edge is much shorter than the other.

    Otherwise the penetrations on the inside of a bend would pile up in one place.
    """
    result = []
    for side, other in ((left, right), (right, left)):
        points = side.copy()
        if len(points) > 4:
            step = np.hypot(*np.gradient(side, axis=0).T) * 2.0  # to the next on this side
            crowded = step < 0.42 * spacing
            very = step < 0.2 * spacing
            for i in np.flatnonzero(crowded).tolist():
                # Penetrations on one side are every second rung.
                turn = (i // 2) % 4
                share = (0.0, 0.33, 0.16, 0.33)[turn] if very[i] else (0.0, 0.22)[turn % 2]
                points[i] = side[i] + share * (other[i] - side[i])
        result.append(points)
    return result[0], result[1]


def _split(start: np.ndarray, end: np.ndarray, limit: float, number: int) -> list[np.ndarray]:
    """Intermediate penetrations for stitches that would be too long to stay in place."""
    length = math.dist(start, end)
    if length <= limit:
        return []
    count = math.ceil(length / (limit * 0.8))
    # Offset them from row to row, or they would form a visible line.
    offset = ((number % 4) - 1.5) / 4.0 / count * 0.9
    return [start + (k / count + offset) * (end - start) for k in range(1, count)]


# Sewing order -----------------------------------------------------------------


@dataclass
class _Link:
    """A connection between two strokes, as seen from one of them."""

    position: float  # on this stroke
    other: int
    other_position: float
    gate: np.ndarray  # the point where the thread passes from one to the other
    is_parent: bool  # this stroke runs across the end of the other one


class _Route:
    """Sews all strokes of a connected shape without interruption."""

    def __init__(self, parts: Decomposition, params: SatinParams, outline: Polygon) -> None:
        self.params = params
        self.outline = outline
        self.strokes = parts.strokes
        self.links: list[list[_Link]] = [[] for _ in parts.strokes]
        for cut in parts.cuts:
            self._add_link(cut)
        self.columns: list[Column | None] = []
        self.parts: list[np.ndarray] = []
        self.position: np.ndarray | None = None
        self.visited: set[int] = set()

    def _add_link(self, cut: Cut) -> None:
        if cut.parent == cut.child:
            return
        child, parent = self.strokes[cut.child], self.strokes[cut.parent]
        at_child = 0.0 if cut.child_end == 0 else child.length
        lengths = arc_lengths(parent.line)
        nearest = int(np.argmin(np.hypot(*(parent.line - cut.middle).T)))
        at_parent = float(lengths[nearest])
        self.links[cut.child].append(_Link(at_child, cut.parent, at_parent, cut.middle, False))
        self.links[cut.parent].append(_Link(at_parent, cut.child, at_child, cut.middle, True))

    # Planning

    def _simulate(self, root: int) -> list[int]:
        """The order in which the strokes get their satin stitches."""
        visited, order = {root}, []

        def visit(number: int) -> None:
            for link in self._ordered_links(number, visited):
                if link.other not in visited:
                    visited.add(link.other)
                    visit(link.other)
            order.append(number)

        visit(root)
        return order

    def _ordered_links(self, number: int, visited: set[int]) -> list[_Link]:
        """Strokes that are easier to reach from elsewhere come last."""

        def is_bridge(link: _Link) -> bool:
            return link.is_parent and any(
                not other.is_parent and other.other != number and other.other not in visited
                for other in self.links[link.other]
            )

        return sorted(self.links[number], key=is_bridge)

    def _choose_root(self, start: Point | None) -> int:
        """Prefer an order in which strokes are sewn before those that cover their ends."""
        candidates = range(len(self.strokes))
        if len(self.strokes) > 24:
            parents = [sum(1 if x.is_parent else -1 for x in links) for links in self.links]
            candidates_list = sorted(candidates, key=lambda i: -parents[i])[:8]
        else:
            candidates_list = list(candidates)
        best, best_score = 0, math.inf
        for root in candidates_list:
            order = self._simulate(root)
            place = {number: i for i, number in enumerate(order)}
            wrong = sum(
                1 for number, links in enumerate(self.links) for x in links
                if x.is_parent and place.get(x.other, -1) > place.get(number, -1)
            )  # fmt: skip
            missing = len(self.strokes) - len(order)
            distance = 0.0
            if start is not None:
                line = self.strokes[root].line
                ends = line if self.strokes[root].closed else line[[0, -1]]
                distance = float(np.hypot(*(ends - start).T).min())
            score = 100.0 * missing + 3.0 * wrong + 0.02 * distance
            score -= 0.002 * self.strokes[root].length
            if score < best_score:
                best, best_score = root, score
        return best

    def _build_columns(self, order: list[int]) -> None:
        place = {number: i for i, number in enumerate(order)}
        for number, stroke in enumerate(self.strokes):
            extend = [0.0, 0.0]
            for link in self.links[number]:
                if link.is_parent or stroke.closed:
                    continue
                end = 0 if link.position <= 0.0 else 1
                covered = place.get(number, 0) < place.get(link.other, 0)
                room = 0.5 * self.strokes[link.other].width
                extend[end] = min(self.params.overlap if covered else 0.12, room)
            for end in (0, 1):
                if stroke.kinds[end] is EndKind.CUT and extend[end] == 0.0:
                    extend[end] = min(self.params.overlap, 0.4 * stroke.width)
            self.columns.append(
                build_column(stroke, self.params, (extend[0], extend[1]), self.outline)
            )

    # Sewing

    def sew(self, start: Point | None) -> list[np.ndarray]:
        root = self._choose_root(start)
        self._build_columns(self._simulate(root))
        runs: list[np.ndarray] = []
        remaining = [root, *(i for i in range(len(self.strokes)) if i != root)]
        for number in remaining:
            if number in self.visited:
                continue
            column = self.columns[number]
            if column is None:
                self.visited.add(number)
                continue
            entry = float(column.at[0])
            if start is not None:
                target = np.array(start)
                ends = column.centre if column.closed else column.centre[[0, -1]]
                nearest = int(np.argmin(np.hypot(*(ends - target).T)))
                entry = float(column.at[nearest] if column.closed else column.at[[0, -1]][nearest])
            self._stroke(number, entry)
            if self.parts:
                runs.append(np.concatenate(self.parts))
                start = (float(runs[-1][-1][0]), float(runs[-1][-1][1]))
            self.parts, self.position = [], None
        return runs

    def _add(self, points: np.ndarray) -> None:
        if len(points):
            self.parts.append(points)
            self.position = points[-1]

    def _go_to(self, target: np.ndarray) -> None:
        if self.position is None:
            return
        path = np.vstack([self.position, target])
        self._add(run_stitches(path, 2.5)[1:])

    def _stroke(self, number: int, entry: float) -> None:
        """Sew a stroke and everything that is reached through it, returning to ``entry``."""
        self.visited.add(number)
        column = self.columns[number]
        if column is None:
            return
        first, last = 0, len(column.at) - 1
        start = column.index(entry)
        if column.closed:
            order = np.arange(start, start + last + 1) % last
            self._half(number, _rolled(column, order), 0, last)
            return
        # An entry close to one end counts as this end.
        margin = 0.6 * float(np.median(column.widths))
        if column.at[start] - column.at[first] < margin:
            halves = [(first, last)]
        elif column.at[last] - column.at[start] < margin:
            halves = [(last, first)]
        else:
            halves = [(start, first), (start, last)]
        for begin, end in halves:
            self._half(number, column, begin, end)

    def _half(self, number: int, column: Column, begin: int, end: int) -> None:
        """Out along the middle, back with satin stitches."""
        low, high = sorted((float(column.at[begin]), float(column.at[end])))
        if column.closed:
            low, high = -math.inf, math.inf
        outward = 1 if end > begin else -1

        def index_of(link: _Link) -> int:
            return int(np.argmin(np.hypot(*(column.centre - link.gate).T))) if column.closed \
                else column.index(link.position)  # fmt: skip

        def pending(bridges: bool) -> list[_Link]:
            links = [
                x for x in self._ordered_links(number, self.visited)
                if x.other not in self.visited and low - 1e-6 <= x.position <= high + 1e-6
            ]  # fmt: skip
            chosen = [x for x in links if bridges or not self._is_bridge(x, number)]
            return sorted(chosen, key=lambda x: outward * index_of(x))

        place = begin
        if self.position is None and not self.links[number] and self.params.underlay == 0:
            place = end  # nothing to connect and no underlay: start at the far end
        else:
            for bridges in (False, True):
                stops = pending(bridges)
                if bridges and not stops:
                    break
                if bridges:  # one more way out and back for strokes left over
                    self._centre_run(column, place, begin)
                    place = begin
                for link in stops:
                    if link.other in self.visited:
                        continue
                    index = index_of(link)
                    if outward * (index - place) < 0:
                        index = place
                    self._centre_run(column, place, index)
                    place = index
                    self._go_to(link.gate)
                    self._stroke(link.other, link.other_position)
                    self._go_to(column.centre[place])
                self._centre_run(column, place, end)
                place = end
            self._underlay(column, begin, end)
        self._add(_satin(column, end, begin, self.params, self.position))

    def _is_bridge(self, link: _Link, number: int) -> bool:
        return link.is_parent and any(
            not x.is_parent and x.other != number and x.other not in self.visited
            for x in self.links[link.other]
        )

    def _centre_run(self, column: Column, first: int, last: int) -> None:
        # Stay clear of the ends, where the running stitch would stick out of the satin.
        if not column.closed:
            margin = min(0.7, 0.3 * float(column.at[-1] - column.at[0]))
            low = column.index(float(column.at[0]) + margin)
            high = column.index(float(column.at[-1]) - margin)
            first, last = (min(max(i, low), high) for i in (first, last))
        if first == last:
            return
        step = 1 if last > first else -1
        points = column.centre[first : None if last + step < 0 else last + step : step]
        self._add(run_stitches(points, 2.5, tolerance=0.15))

    def _underlay(self, column: Column, begin: int, end: int) -> None:
        """Additional underlay for wider columns; starts and finishes at ``end``."""
        step = 1 if end > begin else -1
        indexes = np.arange(begin, end + step, step)
        width = float(np.median(column.widths[indexes]))
        length = abs(float(column.at[end] - column.at[begin]))
        level = self.params.underlay
        if level < 2 or width < (3.0 if level == 2 else 2.2) or length < 3.0:
            return
        inset = np.minimum(_UNDERLAY_INSET / np.maximum(column.widths, 1e-6), 0.3)[:, None]
        left = column.left + inset * (column.right - column.left)
        right = column.right + inset * (column.left - column.right)
        # Back along one edge, forth with a wide zigzag.
        self._add(run_stitches(left[indexes[::-1]], 2.2))
        passes = 1 if level == 2 else 3
        for number in range(passes):
            way = indexes if number % 2 == 0 else indexes[::-1]
            count = max(2, round(length / 1.1))
            rungs = way[np.linspace(0, len(way) - 1, count).round().astype(int)]
            zigzag = np.where((np.arange(count) % 2 == 0)[:, None], right[rungs], left[rungs])
            parts = [zigzag[:1]]
            for k in range(1, count):
                parts.append(np.array([*_split(zigzag[k - 1], zigzag[k], 5.0, k), zigzag[k]]))
            self._add(np.concatenate(parts))


def _rolled(column: Column, order: np.ndarray) -> Column:
    """A closed column that starts at another rung."""
    left, right = column.left[order], column.right[order]
    at = np.linspace(0.0, float(column.at[-1]), len(order))
    return Column(at, column.centre[order], left, right, _advance(left, right), True)
