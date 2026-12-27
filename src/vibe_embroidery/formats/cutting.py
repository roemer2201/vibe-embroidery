"""Cutting templates for applique fabric as SVG in original size."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon

from vibe_embroidery.core.elements import ShapeElement
from vibe_embroidery.core.files import write_atomically

_MARGIN = 5.0
_GAP = 8.0


def cutting_template(pieces: Sequence[ShapeElement], mirrored: bool = False) -> str:
    """An SVG drawing with the outline of every piece of fabric, one below the other.

    ``mirrored`` is needed for iron-on adhesive, where the outline is drawn on the back.
    """
    y = _MARGIN
    width = 60.0
    parts = []
    # Empty outlines have NaN bounds, which would invalidate every following piece.
    usable = (piece for piece in pieces if not piece.geometry.is_empty)
    for number, piece in enumerate(usable, start=1):
        geometry = piece.geometry
        if mirrored:
            geometry = affinity.scale(geometry, -1.0, 1.0, origin=(0, 0))
        low_x, low_y, high_x, high_y = geometry.bounds
        geometry = affinity.translate(geometry, _MARGIN - low_x, y + 6.0 - low_y)
        label = escape(f"{number}: {piece.name}" if piece.name else str(number))
        size = f"{high_x - low_x:.0f} x {high_y - low_y:.0f} mm"
        parts.append(
            f'<g><text x="{_MARGIN}" y="{y + 3.5:.2f}" font-size="3.5" '
            f'font-family="sans-serif">{label} ({size})</text>\n'
            f'<path d="{_path(geometry)}" fill="{piece.patch}" fill-opacity="0.25" '
            f'stroke="#000000" stroke-width="0.2" fill-rule="evenodd"/></g>'
        )
        width = max(width, high_x - low_x + 2 * _MARGIN)
        y += high_y - low_y + 6.0 + _GAP
    height = y - _GAP + _MARGIN
    body = "\n".join(parts)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}mm" height="{height:.2f}mm" '
        f'viewBox="0 0 {width:.2f} {height:.2f}">\n{body}\n</svg>\n'
    )


def write_cutting_template(
    pieces: Sequence[ShapeElement], path: str | Path, mirrored: bool = False
) -> None:
    write_atomically(path, cutting_template(pieces, mirrored).encode("utf-8"))


def _path(geometry: shapely.Geometry) -> str:
    commands = []
    for part in shapely.get_parts(geometry):
        if not isinstance(part, Polygon):
            continue
        for ring in (part.exterior, *part.interiors):
            points = np.asarray(ring.coords)[:-1, :2]
            commands.append("M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in points) + " Z")
    return " ".join(commands)
