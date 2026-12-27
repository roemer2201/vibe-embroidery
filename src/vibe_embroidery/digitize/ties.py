"""Tie-in and tie-off stitches that keep the thread from coming loose."""

from __future__ import annotations

import numpy as np

from vibe_embroidery.digitize.paths import dedupe, path_length, points_at

_LENGTH = 0.8


def _tack(points: np.ndarray) -> np.ndarray:
    """Three small stitches along the first bit of the path and back to its start."""
    head = dedupe(points[:12], 1e-3)
    total = path_length(head)
    if total < 0.3:
        return points[:0]
    reach = min(_LENGTH, total)
    return points_at(head, np.array([reach, 0.45 * reach]))


def tie_in(points: np.ndarray) -> np.ndarray:
    """Secure the beginning: forward, half back, then back to the start."""
    if len(points) < 2:
        return points
    return np.vstack([points[:1], _tack(points), points])


def tie_off(points: np.ndarray) -> np.ndarray:
    """Secure the end in the same way, back into what was just sewn."""
    if len(points) < 2:
        return points
    return tie_in(points[::-1])[::-1]
