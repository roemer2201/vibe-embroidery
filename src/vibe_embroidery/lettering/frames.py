"""Decorative frames around monograms."""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry


class FrameShape(enum.Enum):
    NONE = "none"
    CIRCLE = "circle"
    DOUBLE_CIRCLE = "double_circle"
    OVAL = "oval"
    SQUARE = "square"
    RECTANGLE = "rectangle"
    ROUNDED = "rounded"
    DIAMOND = "diamond"
    SCALLOP = "scallop"
    HEART = "heart"
    WREATH = "wreath"


@dataclass(frozen=True, eq=False)
class Frame:
    """Lines to be drawn and areas to be filled, in millimetres."""

    lines: tuple[LineString, ...] = ()
    areas: BaseGeometry = field(default_factory=MultiPolygon)


def make_frame(shape: FrameShape, content: BaseGeometry, padding: float, width: float) -> Frame:
    """A frame around ``content``.

    ``padding`` is the clear distance to the content, ``width`` the thickness of the line.
    """
    if shape is FrameShape.NONE or content.is_empty:
        return Frame()
    low_x, low_y, high_x, high_y = content.bounds
    centre = ((low_x + high_x) / 2.0, (low_y + high_y) / 2.0)
    half_width, half_height = (high_x - low_x) / 2.0, (high_y - low_y) / 2.0
    room = padding + width / 2.0
    # Distance of the farthest point: much tighter than the diagonal of the bounds
    points = shapely.get_coordinates(shapely.convex_hull(content)) - centre
    radius = float(np.hypot(points[:, 0], points[:, 1]).max()) + room

    lines: list[np.ndarray] = []
    areas: BaseGeometry = MultiPolygon()
    if shape is FrameShape.CIRCLE:
        lines = [_ellipse(radius, radius)]
    elif shape is FrameShape.DOUBLE_CIRCLE:
        lines = [_ellipse(radius, radius), _ellipse(*[radius + 1.2 * width + 1.0] * 2)]
    elif shape is FrameShape.OVAL:
        lines = [_oval(points, half_width, half_height, room)]
    elif shape in (FrameShape.SQUARE, FrameShape.RECTANGLE, FrameShape.ROUNDED):
        a, b = half_width + room, half_height + room
        if shape is FrameShape.SQUARE:
            a = b = max(a, b)
        outline = box(-a, -b, a, b)
        if shape is FrameShape.ROUNDED:
            corner = 0.3 * min(a, b)
            outline = outline.buffer(-corner).buffer(corner, quad_segs=16)
        lines = [np.asarray(outline.exterior.coords)]
    elif shape is FrameShape.DIAMOND:
        lines = [_diamond(points, half_width, half_height, room)]
    elif shape is FrameShape.SCALLOP:
        lines = [_scallop(radius)]
    elif shape is FrameShape.HEART:
        lines = [_heart(points, room)]
    elif shape is FrameShape.WREATH:
        areas = _wreath(1.06 * radius)
    moved = tuple(LineString(line + np.array(centre)) for line in lines)
    return Frame(moved, affinity.translate(areas, *centre))


def _ellipse(a: float, b: float) -> np.ndarray:
    count = max(48, math.ceil(2 * math.pi * max(a, b) / 0.5))
    angle = np.linspace(0.0, 2.0 * math.pi, count + 1)
    result = np.column_stack([a * np.sin(angle), b * np.cos(angle)])
    result[-1] = result[0]
    return result


def _oval(points: np.ndarray, half_width: float, half_height: float, room: float) -> np.ndarray:
    """The ellipse with the proportions of the content that just encloses it."""
    a, b = max(half_width, 1e-6), max(half_height, 1e-6)
    # Moderate extreme proportions, so that long words do not get a sliver of an oval.
    ratio = min(max(a / b, 0.45), 2.6)
    scale = float(np.hypot(points[:, 0] / ratio, points[:, 1]).max())
    a, b = scale * ratio + room, scale + room
    hull = shapely.MultiPoint(points).convex_hull
    for _ in range(8):  # longer axes are not the same as a parallel shift
        lacking = room - LineString(_ellipse(a, b)).distance(hull)
        if lacking <= 0.01:
            break
        a, b = a + 1.2 * lacking, b + 1.2 * lacking
    return _ellipse(a, b)


def _diamond(points: np.ndarray, half_width: float, half_height: float, room: float) -> np.ndarray:
    ratio = min(max(half_width / max(half_height, 1e-6), 0.6), 1.7)
    size = float((np.abs(points[:, 0]) / ratio + np.abs(points[:, 1])).max())
    a, b = size * ratio, size
    grow = room / (b / math.hypot(a, b))  # distance along x for a parallel shift
    factor = (a + grow) / a
    a, b = a * factor, b * factor
    return np.array([(0, -b), (a, 0), (0, b), (-a, 0), (0, -b)], dtype=float)


def _scallop(radius: float) -> np.ndarray:
    """A ring of outward arcs."""
    lobes = max(10, 2 * round(math.pi * radius / 11.0))
    chord = 2.0 * radius * math.sin(math.pi / lobes)
    parts = []
    for i in range(lobes):
        middle = 2.0 * math.pi * (i + 0.5) / lobes
        base = radius * math.cos(math.pi / lobes)
        centre = np.array([base * math.sin(middle), -base * math.cos(middle)])
        sweep = np.linspace(-0.5 * math.pi, 0.5 * math.pi, 17)[: -1 if i + 1 < lobes else None]
        angle = middle + sweep
        parts.append(centre + 0.5 * chord * np.column_stack([np.sin(angle), -np.cos(angle)]))
    result = np.concatenate(parts)
    result[-1] = result[0]
    return result


def _bezier(*points: tuple[float, float]) -> np.ndarray:
    p = np.array(points)[:, None, :]
    t = np.linspace(0.0, 1.0, 33)[:, None]
    while len(p) > 1:
        p = p[:-1] * (1.0 - t) + p[1:] * t
    return np.asarray(p[0])


def _heart(points: np.ndarray, room: float) -> np.ndarray:
    """The smallest heart around the content, starting at its tip."""
    left = np.vstack(
        [
            _bezier((0.0, 1.0), (-0.42, 0.62), (-1.02, 0.26), (-1.02, -0.32)),
            _bezier((-1.02, -0.32), (-1.02, -0.70), (-0.76, -0.94), (-0.48, -0.94))[1:],
            _bezier((-0.48, -0.94), (-0.24, -0.94), (-0.06, -0.80), (0.0, -0.58))[1:],
        ]
    )
    outline = Polygon(np.vstack([left, left[::-1][1:] * (-1.0, 1.0)]))
    hull = shapely.MultiPoint(points).convex_hull
    best: tuple[float, float] | None = None
    # The content may sit a little above or below the middle; take what fits best.
    for offset in np.linspace(-0.2, 0.35, 12).tolist():
        shape = affinity.translate(outline, 0.0, offset)
        low, high = 0.5, 2000.0
        while high - low > 0.05:
            size = (low + high) / 2.0
            if affinity.scale(shape, size, size, origin=(0, 0)).contains(hull):
                high = size
            else:
                low = size
        if best is None or high < best[0]:
            best = (high, offset)
    assert best is not None
    size, offset = best
    shape = affinity.scale(affinity.translate(outline, 0.0, offset), size, size, origin=(0, 0))
    grown = shape.buffer(room, join_style="mitre", mitre_limit=3.0, quad_segs=16)
    ring = np.asarray(grown.exterior.coords)[:-1]
    tip = int(np.argmax(ring[:, 1]))
    return np.vstack([ring[tip:], ring[: tip + 1]])


def _leaf(length: float, width: float) -> Polygon:
    """A pointed leaf from the origin along the x axis."""
    t = np.linspace(0.0, 1.0, 21)
    half = 0.5 * width * np.sin(math.pi * t**0.8)
    upper = np.column_stack([length * t, -half])
    return Polygon(np.vstack([upper, np.column_stack([length * t, half])[::-1][1:-1]]))


def _wreath(radius: float) -> BaseGeometry:
    """Two laurel branches that rise from the bottom and leave a gap at the top.

    The leaves grow from the stems, so each branch is sewn without interruption.
    """
    size = max(5.0, 0.24 * radius)  # length of a leaf, large enough to be sewn
    step = 0.62 * size / radius  # angle between two pairs of leaves
    begin, finish = math.radians(6.0), math.radians(152.0)
    count = max(3, round((finish - begin) / step))
    parts: list[BaseGeometry] = []
    for side in (-1.0, 1.0):
        angles = np.linspace(begin, finish, 60)
        stem = np.column_stack([side * radius * np.sin(angles), radius * np.cos(angles)])
        parts.append(LineString(stem).buffer(0.5))
        for i in range(count):
            angle = begin + (i + 0.6) * (finish - begin) / count
            foot = np.array([side * radius * math.sin(angle), radius * math.cos(angle)])
            # Direction in which the branch grows, as an angle
            growth = math.degrees(math.atan2(-math.sin(angle), side * math.cos(angle)))
            scale = 1.0 - 0.35 * i / count
            for lean in (-38.0, 38.0):
                leaf = affinity.scale(_leaf(size, 0.36 * size), scale, scale, origin=(0, 0))
                leaf = affinity.rotate(leaf, growth + lean, origin=(0, 0))
                parts.append(affinity.translate(leaf, *foot))
        # A leaf at the tip
        growth = math.degrees(math.atan2(-math.sin(finish), side * math.cos(finish)))
        foot = np.array([side * radius * math.sin(finish), radius * math.cos(finish)])
        parts.append(
            affinity.translate(
                affinity.rotate(_leaf(0.65 * size, 0.24 * size), growth, origin=(0, 0)), *foot
            )
        )
    return shapely.union_all(parts)
