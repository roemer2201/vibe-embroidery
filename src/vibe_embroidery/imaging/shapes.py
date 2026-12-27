"""Judge traced areas by their width and find the centre lines of thin ones."""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.digitize.paths import (
    arc_lengths,
    dedupe,
    path_length,
    points_at,
    resample,
    smooth,
)
from vibe_embroidery.digitize.skeleton import Skeleton, build_skeleton
from vibe_embroidery.digitize.strokes import (
    bend_between,
    chain_direction,
    cluster_junctions,
    prune_spurs,
)


def polygons(geometry: BaseGeometry, minimum: float = 0.0) -> list[Polygon]:
    """The polygons in a geometry that are larger than ``minimum`` square millimetres."""
    return [
        part for part in shapely.get_parts(geometry)
        if isinstance(part, Polygon) and part.area > minimum
    ]  # fmt: skip


def narrower_than(area: BaseGeometry, width: float) -> bool:
    """True if no circle with this diameter fits into the area."""
    return area.buffer(-width / 2.0, quad_segs=4).is_empty


def split_by_width(area: Polygon, width: float) -> tuple[BaseGeometry, BaseGeometry]:
    """Separate an area into its wide body and thin parts such as legs or outlines.

    Rounded-off corners of the body do not count as thin parts.
    """
    if narrower_than(area, width):
        return MultiPolygon(), area
    radius = width / 2.0
    body = area.buffer(-radius).buffer(1.02 * radius).intersection(area)
    thin = []
    for rest in polygons(area.difference(body), 0.5):
        # A corner reaches out of the rounded body by less than half the width.
        reach = shapely.hausdorff_distance(rest, rest.intersection(body.buffer(0.05)))
        if math.isnan(reach) or reach >= 1.1 * width:
            thin.append(rest)
    if not thin:
        return area, MultiPolygon()
    parts = shapely.union_all(thin)
    # Both sides overlap a little, so that no gap opens between them.
    joint = parts.buffer(0.6).intersection(body)
    rest_body = area.difference(parts)
    return rest_body, shapely.union_all([parts, joint])


def extend_under(
    area: BaseGeometry, later: BaseGeometry, overlap: float, largest_hole: float
) -> BaseGeometry:
    """Let an area continue under the areas that are sewn on top of it later.

    Embroidery pulls the fabric together; without overlap gaps would open. Holes up to
    ``largest_hole`` square millimetres disappear if something later covers them.
    """
    if later.is_empty or area.is_empty:
        return area
    grown = shapely.union_all([area, area.buffer(overlap).intersection(later)])
    result = []
    for part in polygons(grown):
        holes = []
        for ring in part.interiors:
            hole = Polygon(ring)
            open_area = hole.difference(later).area
            if hole.area > largest_hole or open_area > 0.05 * hole.area + 0.5:
                holes.append(ring)
        result.append(Polygon(part.exterior, holes))
    return shapely.union_all(result)


def centre_lines(area: Polygon) -> list[np.ndarray]:
    """The lines a pen would have drawn to produce this thin area.

    Lines that meet share their end points, so that they can be sewn in one go.
    """
    skeleton = build_skeleton(area)
    if skeleton is None:
        return _long_axis(area)
    prune_spurs(skeleton)
    return _CentreLines(skeleton).lines()


# A chain together with the information whether it is followed backwards
_Step = tuple[int, bool]


class _CentreLines:
    """Joins the branches of a skeleton to smooth lines.

    Near a junction the medial axis is distorted. Branches that continue each other are
    therefore joined first, the distorted part is bridged, and the whole line is smoothed.
    Only then the line is divided at the junctions again.
    """

    def __init__(self, skeleton: Skeleton) -> None:
        self.skeleton = skeleton
        self.chains = skeleton.chains()
        self.cluster, inner = cluster_junctions(skeleton, self.chains, set())
        self.outer = [i for i in range(len(self.chains)) if i not in inner]
        self.radius: dict[int, float] = {}
        for node, cluster in self.cluster.items():
            size = float(skeleton.radius[node])
            self.radius[cluster] = max(size, self.radius.get(cluster, 0.0))
        self.partner = self._pair_up()
        self.place: dict[int, np.ndarray] = {}  # final position of each junction

    def lines(self) -> list[np.ndarray]:
        sequences = self._sequences()
        # Lines through junctions fix their positions; others then end exactly there.
        sequences.sort(key=lambda item: -len(item[0]))
        result: list[np.ndarray] = []
        for sequence, closed in sequences:
            result.extend(self._line(sequence, closed))
        return [line for line in result if len(line) > 1]

    def _junction(self, chain: int, end: int) -> int | None:
        return self.cluster.get(self.chains[chain].nodes[-end])

    def _pair_up(self) -> dict[tuple[int, int], tuple[int, int]]:
        """Connect branch ends that continue each other."""
        members: dict[int, list[tuple[int, int]]] = {}
        for index in self.outer:
            for end in (0, 1):
                junction = self._junction(index, end)
                if junction is not None:
                    members.setdefault(junction, []).append((index, end))
        partner: dict[tuple[int, int], tuple[int, int]] = {}
        for junction, ends in members.items():
            radius = self.radius[junction]
            direction = {
                e: chain_direction(self.skeleton, self.chains[e[0]], e[1], radius) for e in ends
            }
            pairs = sorted(
                (bend_between(direction[a], direction[b]), a, b)
                for i, a in enumerate(ends) for b in ends[i + 1 :]
            )  # fmt: skip
            for bend, a, b in pairs:
                if bend < 50.0 and a not in partner and b not in partner:
                    partner[a], partner[b] = b, a
        return partner

    def _sequences(self) -> list[tuple[list[_Step], bool]]:
        unused = set(self.outer)
        result = []

        def follow(index: int, backwards: bool) -> tuple[list[_Step], bool]:
            steps = [(index, backwards)]
            unused.discard(index)
            while True:
                index, backwards = steps[-1]
                following = self.partner.get((index, 0 if backwards else 1))
                if following is None:
                    return steps, False
                if following[0] not in unused:
                    return steps, following == (steps[0][0], 1 if steps[0][1] else 0)
                unused.discard(following[0])
                steps.append((following[0], following[1] == 1))

        for index in self.outer:
            for end in (0, 1):
                if index in unused and (index, end) not in self.partner:
                    result.append(follow(index, end == 1))
        for index in self.outer:
            if index in unused:
                result.append(follow(index, False))
        return result

    def _line(self, steps: list[_Step], closed: bool) -> list[np.ndarray]:
        skeleton = self.skeleton
        parts: list[np.ndarray] = []
        passed: list[int] = []  # junctions along the line, in order
        for position, (index, backwards) in enumerate(steps):
            chain = self.chains[index]
            points = skeleton.points(chain)
            ends = (0, 1)
            if backwards:
                points, ends = points[::-1], (1, 0)
            before, after = (self._junction(index, e) for e in ends)
            parts.append(self._undistorted(points, before, after))
            last = position + 1 == len(steps)
            if after is not None and (not last or closed):
                passed.append(after)
        whole = dedupe(np.concatenate(parts), 1e-4)
        first, last_step = steps[0], steps[-1]
        width = 2.0 * float(
            np.median(np.concatenate([skeleton.radius[self.chains[i].nodes] for i, _ in steps]))
        )
        single = self.chains[first[0]]
        alone = len(steps) == 1 and single.closed and single.nodes[0] not in self.cluster
        if closed or alone:
            whole = np.vstack([whole, whole[:1]])
        else:
            start = self._junction(first[0], 1 if first[1] else 0)
            finish = self._junction(last_step[0], 0 if last_step[1] else 1)
            whole = self._attach(whole, start, first, 0)
            whole = self._attach(whole, finish, last_step, 1)
        total = path_length(whole)
        if total < 0.3:
            return [whole]
        step = min(0.2, total / 6.0)
        line = smooth(resample(whole, step), min(0.7 * width, 1.0) / step, closed or alone)
        return self._divide(line, passed, closed)

    def _undistorted(self, points: np.ndarray, before: int | None, after: int | None) -> np.ndarray:
        lengths = arc_lengths(points)
        total = float(lengths[-1])
        low = 0.0 if before is None else 0.95 * self.radius[before]
        high = total if after is None else total - 0.95 * self.radius[after]
        keep = (lengths >= low) & (lengths <= high)
        if keep.any():
            return points[keep]
        return points_at(points, np.array([total / 2.0]))

    def _attach(self, line: np.ndarray, junction: int | None, step: _Step, end: int) -> np.ndarray:
        """Let an end of the line reach its junction, or the end of the pen stroke."""
        if junction is None:
            chain = self.chains[step[0]]
            node = chain.nodes[-(end ^ int(step[1]))]
            return _lengthen(line, end, 0.8 * float(self.skeleton.radius[node]))
        if junction not in self.place:
            nodes = [n for n, c in self.cluster.items() if c == junction]
            self.place[junction] = self.skeleton.nodes[nodes].mean(axis=0)
        point = self.place[junction][None, :]
        return np.vstack([point, line]) if end == 0 else np.vstack([line, point])

    def _divide(self, line: np.ndarray, passed: list[int], closed: bool) -> list[np.ndarray]:
        """Cut the line at the junctions it passes and fix their positions."""
        cuts = []
        for junction in passed:
            target = self.place.get(junction)
            if target is None:
                nodes = [n for n, c in self.cluster.items() if c == junction]
                target = self.skeleton.nodes[nodes].mean(axis=0)
            index = int(np.argmin(np.hypot(*(line - target).T)))
            if junction in self.place:
                # Lead the line through the fixed point with a gentle bend.
                shift = self.place[junction] - line[index]
                near = np.clip(1.0 - np.hypot(*(line - line[index]).T) / 1.5, 0.0, 1.0)
                line = line + (near * near * (3.0 - 2.0 * near))[:, None] * shift
            else:
                self.place[junction] = line[index].copy()
            cuts.append(index)
        if not cuts:
            return [line]
        if closed:  # start the ring at a junction
            ring = line[:-1]
            first = cuts[0] % len(ring)
            line = np.vstack([ring[first:], ring[: first + 1]])
            cuts = [(c - first) % len(ring) for c in cuts[1:]]
        bounds = sorted({0, *cuts, len(line) - 1})
        return [line[a : b + 1] for a, b in pairwise(bounds)]


def _lengthen(points: np.ndarray, end: int, amount: float) -> np.ndarray:
    """Continue a line straight ahead: the axis stops short of the end of the stroke."""
    path = points[::-1] if end == 0 else points
    total = path_length(path)
    before, last = points_at(path, np.array([max(0.0, total - 1.0), total]))
    size = math.dist(before, last)
    if size > 1e-9:
        path = np.vstack([path, last + (last - before) / size * amount])
    return path[::-1] if end == 0 else path


def _long_axis(area: Polygon) -> list[np.ndarray]:
    corners = np.asarray(area.minimum_rotated_rectangle.exterior.coords)[:4]
    if len(corners) < 4:
        return []
    middles = (corners + np.roll(corners, -1, axis=0)) / 2.0
    first, second = middles[[0, 2]], middles[[1, 3]]
    longer = max((first, second), key=lambda ends: math.dist(ends[0], ends[1]))
    return [longer]
