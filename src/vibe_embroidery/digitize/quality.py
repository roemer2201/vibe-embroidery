"""Measure how well stitches cover an area."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

# Embroidery thread of the usual weight (40) covers about this width, mm.
THREAD_WIDTH = 0.4


def thread_area(runs: Sequence[np.ndarray], width: float = THREAD_WIDTH) -> BaseGeometry:
    """The surface covered by the thread."""
    lines = [shapely.LineString(r) for r in runs if len(r) > 1]
    if not lines:
        return shapely.Polygon()
    return shapely.union_all(shapely.buffer(lines, width / 2.0, quad_segs=2))


def coverage(area: BaseGeometry, runs: Sequence[np.ndarray]) -> tuple[float, float]:
    """Covered share of the area, and the size of the largest hole in mm2."""
    # The outermost 0.1 mm are a matter of rounding, not of coverage.
    inner = area.buffer(-0.1)
    if inner.is_empty or inner.area < 1e-6:
        return 1.0, 0.0
    missing = inner.difference(thread_area(runs))
    holes = [part.buffer(-0.2).area for part in shapely.get_parts(missing)]
    return 1.0 - missing.area / inner.area, max(holes, default=0.0)
