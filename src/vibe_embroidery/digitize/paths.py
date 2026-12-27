"""Helpers for polylines and running stitches."""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np

EMPTY = np.zeros((0, 2))


def as_points(points: object) -> np.ndarray:
    return np.asarray(points, dtype=np.float64).reshape(-1, 2)


def dedupe(points: np.ndarray, distance: float = 1e-6) -> np.ndarray:
    """Remove points that (nearly) repeat their predecessor."""
    points = as_points(points)
    if len(points) < 2:
        return points
    keep = [0]
    last = points[0]
    for index in range(1, len(points)):
        if math.hypot(*(points[index] - last)) > distance:
            keep.append(index)
            last = points[index]
    return points[keep]


def arc_lengths(points: np.ndarray) -> np.ndarray:
    """Distance from the start of the polyline to each of its points."""
    if len(points) == 0:
        return np.zeros(0)
    steps = np.diff(points, axis=0)
    return np.concatenate([[0.0], np.cumsum(np.hypot(steps[:, 0], steps[:, 1]))])


def path_length(points: np.ndarray) -> float:
    return float(arc_lengths(as_points(points))[-1]) if len(points) else 0.0


def points_at(points: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """Points at the given distances from the start of the polyline."""
    lengths = arc_lengths(points)
    return np.column_stack(
        [np.interp(positions, lengths, points[:, 0]), np.interp(positions, lengths, points[:, 1])]
    )


def resample(points: np.ndarray, step: float) -> np.ndarray:
    """Evenly spaced points along the polyline, including both ends."""
    points = dedupe(points)
    total = path_length(points)
    if len(points) < 2 or total <= 0:
        return points
    count = max(1, round(total / step))
    return points_at(points, np.linspace(0.0, total, count + 1))


def smooth(points: np.ndarray, sigma: float, closed: bool = False) -> np.ndarray:
    """Gaussian smoothing of evenly spaced points; ``sigma`` counts points.

    Open paths keep their end points: the path is mirrored through them, which also
    preserves the direction at the ends.
    """
    count = len(points)
    if count < 3 or sigma <= 0:
        return points
    reach = max(1, math.ceil(3 * sigma))
    offsets = np.arange(-reach, reach + 1)
    kernel = np.exp(-0.5 * (offsets / sigma) ** 2)
    kernel /= kernel.sum()
    if closed:
        ring = points[:-1] if np.allclose(points[0], points[-1]) else points
        padded = np.take(ring, np.arange(-reach, len(ring) + reach), axis=0, mode="wrap")
        result = np.column_stack([np.convolve(padded[:, i], kernel, "valid") for i in range(2)])
        return np.vstack([result, result[:1]]) if len(ring) != count else result
    index = np.arange(-reach, count + reach)
    inside = np.clip(index, 0, count - 1)
    before, after = index < 0, index >= count
    padded = points[inside].copy()
    padded[before] = 2 * points[0] - points[np.minimum(-index[before], count - 1)]
    padded[after] = 2 * points[-1] - points[np.maximum(2 * (count - 1) - index[after], 0)]
    result = np.column_stack([np.convolve(padded[:, i], kernel, "valid") for i in range(2)])
    result[0], result[-1] = points[0], points[-1]
    return result


def corner_indexes(points: np.ndarray, degrees: float, closed: bool = False) -> list[int]:
    """Indexes of vertices where the direction changes by more than ``degrees``."""
    ring = points[:-1] if closed else points
    if len(ring) < 3:
        return []
    before = ring - np.roll(ring, 1, axis=0)
    after = np.roll(ring, -1, axis=0) - ring
    cross = before[:, 0] * after[:, 1] - before[:, 1] * after[:, 0]
    dot = (before * after).sum(axis=1)
    angle = np.degrees(np.abs(np.arctan2(cross, dot)))
    if not closed:
        angle[0] = angle[-1] = 0.0
    return [int(i) for i in np.flatnonzero(angle > degrees)]


def _deviation(path: np.ndarray, lengths: np.ndarray, cuts: np.ndarray) -> float:
    """Largest distance between the path and the chords between the cut positions."""
    chords = np.column_stack(
        [np.interp(cuts, lengths, path[:, 0]), np.interp(cuts, lengths, path[:, 1])]
    )
    segment = np.clip(np.searchsorted(cuts, lengths, side="right") - 1, 0, len(cuts) - 2)
    start, end = chords[segment], chords[segment + 1]
    direction = end - start
    norm = np.hypot(direction[:, 0], direction[:, 1])
    offset = path - start
    cross = direction[:, 0] * offset[:, 1] - direction[:, 1] * offset[:, 0]
    distance = np.where(norm > 1e-9, np.abs(cross) / np.maximum(norm, 1e-9), np.hypot(*offset.T))
    return float(distance.max())


def run_stitches(
    points: np.ndarray,
    length: float = 2.5,
    tolerance: float = 0.12,
    min_length: float = 0.8,
    corner: float = 40.0,
) -> np.ndarray:
    """Place needle penetrations along a polyline.

    Every corner gets a penetration. In between, stitches have equal length: at most
    ``length``, and shorter in curves so that the thread stays within ``tolerance`` of
    the path, but not below ``min_length`` for the sake of roundness.
    """
    points = dedupe(points)
    if len(points) < 2:
        return points
    cuts = [0, *corner_indexes(points, corner), len(points) - 1]
    result = [points[:1]]
    for first, last in pairwise(cuts):
        section = points[first : last + 1]
        lengths = arc_lengths(section)
        total = lengths[-1]
        count = max(1, math.ceil(total / length - 1e-6))
        dense_count = max(len(section), math.ceil(total / 0.2) + 1)
        dense_at = np.union1d(lengths, np.linspace(0.0, total, dense_count))
        dense = points_at(section, dense_at)
        while total / (count + 1) >= min_length:
            if _deviation(dense, dense_at, np.linspace(0.0, total, count + 1)) <= tolerance:
                break
            count += max(1, count // 6)
        result.append(points_at(section, np.linspace(0.0, total, count + 1))[1:])
    return np.concatenate(result)


def triple(points: np.ndarray) -> np.ndarray:
    """Triple stitch: every stitch forward, back and forward again."""
    if len(points) < 2:
        return points
    out = [points[0]]
    for a, b in pairwise(points):
        out.extend((b, a, b))
    return np.array(out)


def drop_short(points: np.ndarray, minimum: float) -> np.ndarray:
    """Remove penetrations closer than ``minimum`` to the previous one.

    The last point always stays; its predecessor gives way instead.
    """
    result = dedupe(points, minimum)
    if len(result) and not np.allclose(result[-1], points[-1]):
        if len(result) > 1:
            result = result.copy()
            result[-1] = points[-1]
        else:
            result = np.vstack([result, points[-1:]])
    return result


def split_long(points: np.ndarray, limit: float) -> np.ndarray:
    """Divide all stitches that are longer than ``limit`` into equal parts."""
    size = np.hypot(*np.diff(points, axis=0).T)
    if not (size > limit).any():
        return points
    result = [points[:1]]
    for i, length in enumerate(size.tolist()):
        if length > limit:
            steps = np.linspace(0.0, 1.0, math.ceil(length / limit) + 1)[1:, None]
            result.append(points[i] + steps * (points[i + 1] - points[i]))
        else:
            result.append(points[i + 1 : i + 2])
    return np.concatenate(result)
