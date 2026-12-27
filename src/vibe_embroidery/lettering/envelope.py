"""Bend letters into shapes, as in round or diamond monograms.

A letter is placed into a cell with four curved sides. Coons patches fill the inside of
the cell smoothly: a letter next to the edge of a circle follows the curve with its
outer stroke, while its inner side stays straight.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

# A curve maps positions from 0 to 1 (array) to points.
Curve = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True)
class Cell:
    """Four sides; top and bottom run from left to right, the others from top to bottom."""

    top: Curve
    bottom: Curve
    left: Curve
    right: Curve

    def place(self, outline: BaseGeometry) -> BaseGeometry:
        """Fit an outline into the cell."""
        low_x, low_y, high_x, high_y = outline.bounds
        width, height = high_x - low_x, high_y - low_y
        if width <= 0 or height <= 0:
            return outline
        corners = np.array([0.0, 1.0])
        top_left, top_right = self.top(corners)
        bottom_left, bottom_right = self.bottom(corners)

        def bend(points: np.ndarray) -> np.ndarray:
            u = (points[:, 0] - low_x) / width
            v = (points[:, 1] - low_y) / height
            a, b = u[:, None], v[:, None]
            across = (1 - b) * self.top(u) + b * self.bottom(u)
            along = (1 - a) * self.left(v) + a * self.right(v)
            flat = (1 - b) * ((1 - a) * top_left + a * top_right) + b * (
                (1 - a) * bottom_left + a * bottom_right
            )
            return across + along - flat

        # Straight lines become curves and need points in between.
        fine = shapely.segmentize(outline, max(width, height) / 60.0)
        return shapely.make_valid(shapely.transform(fine, bend)).buffer(0)


def line(start: tuple[float, float], end: tuple[float, float]) -> Curve:
    a, b = np.array(start), np.array(end)
    return lambda t: a + np.asarray(t)[:, None] * (b - a)


def polyline(*points: tuple[float, float]) -> Curve:
    path = np.array(points)
    position = np.linspace(0.0, 1.0, len(path))
    return lambda t: np.column_stack([np.interp(t, position, path[:, i]) for i in (0, 1)])


def arc(radius: float, start: float, end: float) -> Curve:
    """Part of a circle around the origin; angles in degrees, 0 = right, 90 = bottom."""

    def curve(t: np.ndarray) -> np.ndarray:
        angle = np.radians(start + np.asarray(t) * (end - start))
        return radius * np.column_stack([np.cos(angle), np.sin(angle)])

    return curve


def round_cells(radius: float, gap: float, middle: float = 0.36) -> list[Cell]:
    """Three cells that form a circle. ``middle`` is the share of the middle letter."""
    inner = middle * radius
    side = inner + gap
    # Angles at which the vertical borders meet the circle
    at_inner = math.degrees(math.acos(min(1.0, inner / radius)))
    at_side = math.degrees(math.acos(min(1.0, side / radius)))
    corner = 40.0  # where the outer side of the left letter turns into its upper side
    height = radius * math.sin(math.radians(at_inner))
    side_height = radius * math.sin(math.radians(at_side))
    return [
        Cell(
            arc(radius, 180 + corner, 180 + at_side),
            arc(radius, 180 - corner, 180 - at_side),
            arc(radius, 180 + corner, 180 - corner),
            line((-side, -side_height), (-side, side_height)),
        ),
        Cell(
            arc(radius, 180 + at_inner, 360 - at_inner),
            arc(radius, 180 - at_inner, at_inner),
            line((-inner, -height), (-inner, height)),
            line((inner, -height), (inner, height)),
        ),
        Cell(
            arc(radius, 360 - at_side, 360 - corner),
            arc(radius, at_side, corner),
            line((side, -side_height), (side, side_height)),
            arc(radius, -corner, corner),
        ),
    ]


def diamond_cells(half_width: float, half_height: float, gap: float) -> list[Cell]:
    """Three cells that form a diamond standing on its tip."""

    def height_at(x: float) -> float:
        return half_height * (1.0 - abs(x) / half_width)

    inner = 0.27 * half_width
    side = inner + gap
    outer = half_width * 0.80
    top, low = height_at(side), height_at(outer)
    middle = height_at(inner)
    return [
        Cell(
            line((-outer, -low), (-side, -top)),
            line((-outer, low), (-side, top)),
            line((-outer, -low), (-outer, low)),
            line((-side, -top), (-side, top)),
        ),
        Cell(
            polyline((-inner, -middle), (0.0, -half_height), (inner, -middle)),
            polyline((-inner, middle), (0.0, half_height), (inner, middle)),
            line((-inner, -middle), (-inner, middle)),
            line((inner, -middle), (inner, middle)),
        ),
        Cell(
            line((side, -top), (outer, -low)),
            line((side, top), (outer, low)),
            line((side, -top), (side, top)),
            line((outer, -low), (outer, low)),
        ),
    ]
