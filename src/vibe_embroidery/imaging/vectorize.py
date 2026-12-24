"""Turn a map of colour numbers into smooth outlines.

Neighbouring areas share their border: the border lines are traced and smoothed once and
then assembled to areas. Smoothing every area on its own would leave gaps and overlaps.
"""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.digitize.paths import arc_lengths, dedupe, points_at, smooth

_CORNER = 52.0  # degrees


def trace_areas(
    labels: np.ndarray, resolution: float, grain: float = 1.0, count: int | None = None
) -> list[BaseGeometry]:
    """Outlines of all areas with the numbers 0 .. count - 1, in millimetres.

    The origin is the middle of the picture. ``grain`` is the size of an original pixel
    in pixels of the map: details below it are artefacts and get smoothed away.
    """
    count = int(labels.max()) + 1 if count is None else count
    height, width = labels.shape
    lines = []
    for chain, closed in _trace_borders(labels):
        line = _smooth_border(chain, closed, grain)
        if len(line) >= 2:
            lines.append(shapely.LineString(line))
    result: list[list[Polygon]] = [[] for _ in range(max(count, 0))]
    if lines:
        faces = shapely.get_parts(shapely.polygonize([shapely.union_all(lines)]))
        inside = shapely.get_coordinates(shapely.point_on_surface(faces))
        rows = np.clip(np.floor(inside[:, 1]).astype(int), 0, height - 1)
        columns = np.clip(np.floor(inside[:, 0]).astype(int), 0, width - 1)
        for face, number in zip(faces, labels[rows, columns].tolist(), strict=True):
            if 0 <= number < count:
                result[number].append(face)
    scale = 1.0 / resolution
    matrix = [scale, 0, 0, scale, -width * scale / 2.0, -height * scale / 2.0]
    areas = []
    for members in result:
        merged = shapely.union_all(members) if members else MultiPolygon()
        moved = shapely.transform(
            merged, lambda c: c * matrix[0] + np.array([matrix[4], matrix[5]])
        )
        areas.append(moved)
    return areas


def _trace_borders(labels: np.ndarray) -> list[tuple[np.ndarray, bool]]:
    """Follow the lines between pixels of different numbers.

    Returns chains of grid points between the places where three or more areas meet, and
    whether a chain is closed.
    """
    height, width = labels.shape
    outside = int(labels.min()) - 1
    padded = np.full((height + 2, width + 2), outside, dtype=np.int32)
    padded[1:-1, 1:-1] = labels
    # down[r, c]: border from grid point (r, c) to (r + 1, c); right: to (r, c + 1)
    down = np.zeros((height + 1, width + 1), dtype=bool)
    down[:height] = padded[1:-1, :-1] != padded[1:-1, 1:]
    right = np.zeros((height + 1, width + 1), dtype=bool)
    right[:, :width] = padded[:-1, 1:-1] != padded[1:, 1:-1]
    degree = down.astype(np.int8) + right
    degree[1:] += down[:-1]
    degree[:, 1:] += right[:, :-1]

    stride = width + 1
    go_down, go_right = down.ravel().tolist(), right.ravel().tolist()
    degrees = degree.ravel().tolist()

    def leave(node: int) -> int:
        """Follow one unused border from a grid point and mark it as used; -1 if none."""
        if go_right[node]:
            go_right[node] = False
            return node + 1
        if go_down[node]:
            go_down[node] = False
            return node + stride
        if node % stride and go_right[node - 1]:
            go_right[node - 1] = False
            return node - 1
        if node >= stride and go_down[node - stride]:
            go_down[node - stride] = False
            return node - stride
        return -1

    chains: list[tuple[np.ndarray, bool]] = []

    def follow(start: int) -> None:
        nodes = [start]
        node = leave(start)
        while node >= 0:
            nodes.append(node)
            if node == start or degrees[node] != 2:
                break
            node = leave(node)
        points = np.array(nodes)
        closed = len(nodes) > 2 and nodes[0] == nodes[-1]
        chains.append((np.column_stack([points % stride, points // stride]), closed))

    for start in np.flatnonzero(degree.ravel() > 2).tolist():
        for _ in range(degrees[start]):
            if (
                go_right[start]
                or go_down[start]
                or (
                    (start % stride and go_right[start - 1])
                    or (start >= stride and go_down[start - stride])
                )
            ):
                follow(start)
    for start in np.flatnonzero(degree.ravel() == 2).tolist():
        if go_right[start] or go_down[start]:
            follow(start)
    return chains


def _smooth_border(chain: np.ndarray, closed: bool, grain: float) -> np.ndarray:
    """Replace the steps of a pixel border by a smooth line that keeps real corners."""
    points = chain.astype(np.float64)
    if len(points) < 3:
        return points
    middles = (points[:-1] + points[1:]) / 2.0
    fixed_ends = not closed
    if closed:
        path = np.vstack([middles, middles[:1]])
    else:
        path = np.vstack([points[:1], middles, points[-1:]])
    corners = _find_corners(path, closed, 3.2 * grain)
    if closed and corners:
        # Start at a corner, so that it is kept as the end of a section.
        ring = path[:-1]
        path = np.vstack([ring[corners[0] :], ring[: corners[0] + 1]])
        corners = [c - corners[0] for c in corners[1:]]
        fixed_ends = True
    sigma = 1.35 * grain
    if not fixed_ends:
        line = smooth(_even(path), sigma / 0.7, closed=True)
        return np.asarray(shapely.LineString(line).simplify(0.12 * grain + 0.08).coords)
    cuts = [0, *corners, len(path) - 1]
    parts: list[np.ndarray] = []
    for first, last in pairwise(cuts):
        section = path[first : last + 1]
        if len(section) > 2:
            section = smooth(_even(section), sigma / 0.7)
        if len(section) > 1:
            section = np.asarray(shapely.LineString(section).simplify(0.12 * grain + 0.08).coords)
        parts.append(section if not parts else section[1:])
    return dedupe(np.concatenate(parts), 1e-6)


def _even(points: np.ndarray) -> np.ndarray:
    lengths = arc_lengths(points)
    count = max(2, math.ceil(lengths[-1] / 0.7) + 1)
    return points_at(points, np.linspace(0.0, lengths[-1], count))


def _find_corners(path: np.ndarray, closed: bool, reach: float) -> list[int]:
    """Places where the direction, measured over ``reach`` pixels, changes sharply."""
    lengths = arc_lengths(path)
    total = float(lengths[-1])
    if total < 4.0 * reach:
        return []
    if closed:
        before = points_at(path, (lengths - reach) % total)
        after = points_at(path, (lengths + reach) % total)
    else:
        before = points_at(path, np.maximum(lengths - reach, 0.0))
        after = points_at(path, np.minimum(lengths + reach, total))
    a, b = path - before, after - path
    cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    bend = np.degrees(np.abs(np.arctan2(cross, (a * b).sum(axis=1))))
    if closed:
        bend[-1] = 0.0
    else:
        bend[(lengths < reach) | (lengths > total - reach)] = 0.0
    chosen: list[int] = []
    for index in np.argsort(-bend, kind="stable").tolist():
        if bend[index] < _CORNER:
            break
        gaps = [abs(lengths[index] - lengths[c]) for c in chosen]
        if closed:
            gaps = [min(g, total - g) for g in gaps]
        if all(g > 1.1 * reach for g in gaps):
            chosen.append(index)
    return sorted(chosen)
