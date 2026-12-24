"""Running stitch along networks of lines with as few interruptions as possible.

Lines that share end points form a graph. Every line has to be sewn, so the thread
follows an Euler path. Where the graph does not allow one, short sections are sewn
twice, which is hardly visible and avoids trimming the thread.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from vibe_embroidery.digitize.paths import (
    as_points,
    dedupe,
    path_length,
    run_stitches,
    triple,
)

_JOIN = 0.05  # end points closer than this are the same node, mm


@dataclass
class _Edge:
    a: int
    b: int
    points: np.ndarray  # from a to b
    length: float
    repeat: bool = False  # an additional pass over a line that is sewn anyway


def sew_network(
    lines: Sequence[np.ndarray],
    length: float = 2.5,
    passes: int = 1,
    start: tuple[float, float] | None = None,
) -> list[np.ndarray]:
    """Sew all lines; one run per connected group. ``passes`` is 1, 2 or 3."""
    nodes, edges = _build(lines)
    groups = _components(len(nodes), edges)
    position = np.array(start) if start is not None else None
    runs: list[np.ndarray] = []
    while groups:
        if position is None:
            group = groups.pop(0)
        else:
            distances = [
                min(math.dist(position, nodes[n]) for e in g for n in (e.a, e.b)) for g in groups
            ]
            group = groups.pop(int(np.argmin(distances)))
        path = _euler_path(nodes, group, doubled=passes == 2, near=position)
        run = _stitch(path, length, passes)
        if len(run) > 1:
            runs.append(run)
            position = run[-1]
    return runs


def _build(lines: Sequence[np.ndarray]) -> tuple[list[np.ndarray], list[_Edge]]:
    nodes: list[np.ndarray] = []
    cells: dict[tuple[int, int], list[int]] = {}

    def node(point: np.ndarray) -> int:
        cx, cy = int(point[0] // _JOIN), int(point[1] // _JOIN)
        for x in (cx - 1, cx, cx + 1):
            for y in (cy - 1, cy, cy + 1):
                for number in cells.get((x, y), ()):
                    if math.dist(nodes[number], point) <= _JOIN:
                        return number
        nodes.append(point)
        cells.setdefault((cx, cy), []).append(len(nodes) - 1)
        return len(nodes) - 1

    edges = []
    for line in lines:
        points = dedupe(as_points(line))
        if len(points) < 2:
            continue
        size = path_length(points)
        if size > 0.1:
            edges.append(_Edge(node(points[0]), node(points[-1]), points, size))
    return nodes, edges


def _components(count: int, edges: list[_Edge]) -> list[list[_Edge]]:
    parent = list(range(count))

    def find(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for edge in edges:
        parent[find(edge.a)] = find(edge.b)
    groups: dict[int, list[_Edge]] = {}
    for edge in edges:
        groups.setdefault(find(edge.a), []).append(edge)
    return list(groups.values())


def _euler_path(
    nodes: list[np.ndarray], group: list[_Edge], doubled: bool, near: np.ndarray | None
) -> list[tuple[_Edge, bool]]:
    """Order the edges to one continuous path: (edge, reversed)."""
    edges = list(group)
    if doubled:
        edges += [_Edge(e.a, e.b, e.points, e.length, True) for e in group]
    degree: dict[int, int] = {}
    for edge in edges:
        degree[edge.a] = degree.get(edge.a, 0) + 1
        degree[edge.b] = degree.get(edge.b, 0) + 1
    odd = [n for n, d in degree.items() if d % 2]
    begin = None
    if odd:
        extra, begin = _pair_up(nodes, group, odd, near)
        edges += extra
    if begin is None:
        begin = (
            next(iter(degree))
            if near is None
            else min(degree, key=lambda n: math.dist(nodes[n], near))
        )

    # Hierholzer's algorithm
    adjacent: dict[int, list[int]] = {}
    for number, edge in enumerate(edges):
        adjacent.setdefault(edge.a, []).append(number)
        adjacent.setdefault(edge.b, []).append(number)
    used = [False] * len(edges)
    stack: list[tuple[int, int, bool]] = [(begin, -1, False)]
    path: list[tuple[_Edge, bool]] = []
    while stack:
        node, number, reverse = stack[-1]
        options = adjacent[node]
        while options and used[options[-1]]:
            options.pop()
        if options:
            following = options.pop()
            used[following] = True
            edge = edges[following]
            backwards = edge.a != node
            stack.append((edge.a if backwards else edge.b, following, backwards))
        else:
            stack.pop()
            if number >= 0:
                path.append((edges[number], reverse))
    path.reverse()
    return path


def _pair_up(
    nodes: list[np.ndarray], group: list[_Edge], odd: list[int], near: np.ndarray | None
) -> tuple[list[_Edge], int]:
    """Repeat short sections so that at most two nodes keep an odd number of lines."""
    adjacent: dict[int, list[tuple[int, _Edge]]] = {}
    for edge in group:
        adjacent.setdefault(edge.a, []).append((edge.b, edge))
        adjacent.setdefault(edge.b, []).append((edge.a, edge))
    pairs: list[tuple[float, int, int]] = []
    trees: dict[int, dict[int, tuple[int, _Edge]]] = {}
    others = set(odd)
    for source in odd:
        distance, tree = {source: 0.0}, {}
        queue = [(0.0, source)]
        found = 0
        while queue and found < 12:  # the nearest partners are sufficient
            d, node = heapq.heappop(queue)
            if d > distance[node]:
                continue
            if node in others and node != source:
                pairs.append((d, source, node))
                found += 1
            for other, edge in adjacent[node]:
                if d + edge.length < distance.get(other, math.inf):
                    distance[other] = d + edge.length
                    tree[other] = (node, edge)
                    heapq.heappush(queue, (distance[other], other))
        trees[source] = tree
    free = set(odd)
    extra: list[_Edge] = []
    for _, a, b in sorted(pairs, key=lambda p: p[0]):
        if len(free) <= 2:
            break
        if a in free and b in free:
            free -= {a, b}
            node = b
            while node != a:
                previous, edge = trees[a][node]
                extra.append(_Edge(edge.a, edge.b, edge.points, edge.length, True))
                node = previous
    # Nodes without a partner nearby (rare): connect them the long way round.
    while len(free) > 2:
        a = free.pop()
        reachable = [n for n in free if n in trees[a]]
        if not reachable:
            continue
        node = reachable[0]
        free.discard(node)
        while node != a:
            previous, edge = trees[a][node]
            extra.append(_Edge(edge.a, edge.b, edge.points, edge.length, True))
            node = previous
    ends = sorted(free)
    if near is not None and ends:
        return extra, min(ends, key=lambda n: math.dist(nodes[n], near))
    return extra, ends[0] if ends else odd[0]


def _stitch(path: list[tuple[_Edge, bool]], length: float, passes: int) -> np.ndarray:
    parts: list[np.ndarray] = []
    for edge, backwards in path:
        # A slightly different length keeps the holes of two passes apart.
        points = run_stitches(edge.points, length * (0.86 if edge.repeat else 1.0))
        if passes == 3 and not edge.repeat:
            points = triple(points)
        if backwards:
            points = points[::-1]
        parts.append(points if not parts else points[1:])
    return np.concatenate(parts) if parts else np.zeros((0, 2))
