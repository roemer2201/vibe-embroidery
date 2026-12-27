"""The medial axis of an area: its centre lines, with the distance to the outline.

The outline is sampled densely; the Voronoi diagram of the samples then approximates
the medial axis. Each edge of the diagram separates two samples, its *feet*: the closest
outline points on either side. The full medial axis has a branch into every corner. Those
branches are recognised by their feet: they lie almost as far apart along the outline as
through the area. On a real centre line, the way along the outline is much longer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from scipy.spatial import QhullError, Voronoi
from shapely.geometry import Polygon

from vibe_embroidery.digitize.paths import arc_lengths, corner_indexes, dedupe, points_at

# Way along the outline divided by the distance through the area. A right-angled corner
# yields 1.41, a round end 1.57, a square end 2.0 at its base.
_MIN_RATIO = 1.7


@dataclass
class Edge:
    """A piece of the medial axis between two nodes, with its two feet (samples)."""

    a: int
    b: int
    foot1: int
    foot2: int

    def other(self, node: int) -> int:
        return self.b if node == self.a else self.a


@dataclass
class Chain:
    """Edges in sequence between two key nodes (branch points, ends or corners)."""

    nodes: list[int]
    edges: list[int]

    @property
    def closed(self) -> bool:
        return self.nodes[0] == self.nodes[-1]


@dataclass
class Skeleton:
    """Medial axis as a graph."""

    samples: np.ndarray  # outline points
    ring: np.ndarray  # ring number per sample
    position: np.ndarray  # distance along the ring per sample
    ring_length: np.ndarray
    nodes: np.ndarray  # node coordinates
    radius: np.ndarray  # distance of each node from the outline
    edges: list[Edge]
    adjacent: dict[int, list[int]] = field(default_factory=dict)  # node -> edge numbers

    def rebuild(self, alive: set[int]) -> None:
        """Keep only the given edges."""
        self.adjacent = {}
        for number in sorted(alive):
            edge = self.edges[number]
            self.adjacent.setdefault(edge.a, []).append(number)
            self.adjacent.setdefault(edge.b, []).append(number)

    @property
    def alive(self) -> set[int]:
        return {e for edges in self.adjacent.values() for e in edges}

    def points(self, chain: Chain) -> np.ndarray:
        return self.nodes[chain.nodes]

    def outline_between(self, first: int, second: int) -> np.ndarray | None:
        """Samples on the shorter way along the outline, None for different rings."""
        if self.ring[first] != self.ring[second]:
            return None
        members = np.flatnonzero(self.ring == self.ring[first])
        start, count = int(members[0]), len(members)
        i, j = first - start, second - start
        length = self.ring_length[self.ring[first]]
        forward = (self.position[second] - self.position[first]) % length
        if forward <= length - forward:
            index = np.arange(i, i + (j - i) % count + 1) % count
        else:
            index = np.arange(i, i - (i - j) % count - 1, -1) % count
        return self.samples[start + index]

    def chains(self, breaks: set[int] | None = None) -> list[Chain]:
        """Split the graph at its key nodes and at the additional ``breaks``."""
        breaks = breaks or set()
        key = {n for n, e in self.adjacent.items() if len(e) != 2} | (breaks & set(self.adjacent))
        used: set[int] = set()
        result: list[Chain] = []

        def follow(node: int, number: int) -> Chain:
            nodes, edges = [node], []
            while True:
                used.add(number)
                edges.append(number)
                node = self.edges[number].other(node)
                nodes.append(node)
                if node in key:
                    break
                following = [e for e in self.adjacent[node] if e not in used]
                if not following:
                    break
                number = following[0]
            return Chain(nodes, edges)

        for node in sorted(key):
            for number in self.adjacent[node]:
                if number not in used:
                    result.append(follow(node, number))
        for number in sorted(self.alive - used):  # loops without any key node
            if number not in used:
                result.append(follow(self.edges[number].a, number))
        return result


def suitable_step(polygon: Polygon) -> float:
    """Sample distance that resolves the typical width of the shape."""
    mean_width = 2.0 * polygon.area / max(polygon.length, 1e-9)
    return min(max(mean_width / 6.0, 0.05), 0.3)


def build_skeleton(polygon: Polygon, step: float | None = None) -> Skeleton | None:
    """Compute the medial axis. Returns None for shapes without one (dots, squares)."""
    step = step or suitable_step(polygon)
    rings: list[np.ndarray] = []
    ring_ids: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    lengths: list[float] = []
    for ring in (polygon.exterior, *polygon.interiors):
        points = _sample_ring(np.asarray(ring.coords)[:, :2], step)
        if len(points) < 3:
            continue
        steps = np.hypot(*(np.roll(points, -1, axis=0) - points).T)
        rings.append(points)
        ring_ids.append(np.full(len(points), len(lengths)))
        positions.append(np.concatenate([[0.0], np.cumsum(steps)[:-1]]))
        lengths.append(float(steps.sum()))
    if not rings:
        return None
    samples = np.concatenate(rings)
    ring_of = np.concatenate(ring_ids)
    position = np.concatenate(positions)
    ring_length = np.array(lengths)
    if len(samples) < 4:
        return None
    try:
        diagram = Voronoi(samples)
    except QhullError:
        return None

    vertices = diagram.vertices
    ridge_nodes = np.asarray(diagram.ridge_vertices)
    ridge_feet = np.asarray(diagram.ridge_points)
    finite = (ridge_nodes >= 0).all(axis=1)
    ridge_nodes, ridge_feet = ridge_nodes[finite], ridge_feet[finite]
    shapely.prepare(polygon)
    inside = shapely.contains_xy(polygon, vertices[:, 0], vertices[:, 1])
    keep = inside[ridge_nodes].all(axis=1)
    keep &= _outline_ratio(samples, ring_of, position, ring_length, ridge_feet) >= _MIN_RATIO
    ridge_nodes, ridge_feet = ridge_nodes[keep], ridge_feet[keep]
    if len(ridge_nodes) == 0:
        return None

    # Regular shapes produce several vertices in the same place; merge them.
    used, compact = np.unique(ridge_nodes, return_inverse=True)
    compact = compact.reshape(-1, 2)
    keys = np.round(vertices[used] / 1e-4).astype(np.int64)
    _, first, merged = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    merged = merged.reshape(-1)
    nodes = vertices[used][first]
    ends = merged[compact]
    edges, seen = [], set()
    for (a, b), (p, q) in zip(ends.tolist(), ridge_feet.tolist()):
        if a != b and (min(a, b), max(a, b)) not in seen:
            seen.add((min(a, b), max(a, b)))
            edges.append(Edge(a, b, p, q))
    radius = np.full(len(nodes), np.inf)
    for edge in edges:
        for node in (edge.a, edge.b):
            distance = math.dist(nodes[node], samples[edge.foot1])
            radius[node] = min(radius[node], distance)
    skeleton = Skeleton(samples, ring_of, position, ring_length, nodes, radius, edges)
    skeleton.rebuild(set(range(len(edges))))
    _drop_fragments(skeleton)
    return skeleton if skeleton.adjacent else None


def _sample_ring(points: np.ndarray, step: float) -> np.ndarray:
    """Evenly spaced outline points that include all corners (open ring)."""
    points = dedupe(points)
    if len(points) < 4:
        return points[:-1]
    corners = corner_indexes(points, 18.0, closed=True) or [0]
    ring = points[:-1]
    result = []
    for number, first in enumerate(corners):
        last = corners[(number + 1) % len(corners)]
        span = (last - first) % len(ring) or len(ring)
        section = ring[np.arange(first, first + span + 1) % len(ring)]
        total = arc_lengths(section)[-1]
        count = max(1, math.ceil(total / step))
        result.append(points_at(section, np.linspace(0.0, total, count + 1))[:-1])
    return np.concatenate(result)


def _outline_ratio(
    samples: np.ndarray,
    ring: np.ndarray,
    position: np.ndarray,
    ring_length: np.ndarray,
    feet: np.ndarray,
) -> np.ndarray:
    p, q = feet[:, 0], feet[:, 1]
    along = np.abs(position[p] - position[q])
    along = np.minimum(along, ring_length[ring[p]] - along)
    across = np.maximum(np.hypot(*(samples[p] - samples[q]).T), 1e-9)
    return np.where(ring[p] == ring[q], along / across, np.inf)


def _drop_fragments(skeleton: Skeleton) -> None:
    """Keep the main axis only.

    The axis of a connected area is connected. Other parts are the remains of branches
    into corners, whose beginning was already removed.
    """
    unseen = set(skeleton.adjacent)
    longest, main = -1.0, set[int]()
    while unseen:
        start = unseen.pop()
        stack, edges, length = [start], set[int](), 0.0
        while stack:
            node = stack.pop()
            for number in skeleton.adjacent[node]:
                if number not in edges:
                    edges.add(number)
                    edge = skeleton.edges[number]
                    length += math.dist(skeleton.nodes[edge.a], skeleton.nodes[edge.b])
                    other = edge.other(node)
                    if other in unseen:
                        unseen.discard(other)
                        stack.append(other)
        if length > longest:
            longest, main = length, edges
    skeleton.rebuild(main)
