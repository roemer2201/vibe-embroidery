"""Appliques: pieces of fabric that are sewn on along their edge.

Every piece takes three steps. The machine stops between them because each step has a
thread colour of its own:

1. Placement line: shows where the fabric belongs.
2. Tack-down line: holds the fabric, which can then be cut back to the seam.
3. Cover stitch: hides the raw edge.

Pieces may overlap, sewn from back to front. Where a later piece hides the edge of an
earlier one, only the cover stitch is left out. The other lines stay complete, because
the lower fabric has to be held everywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

from vibe_embroidery.core.elements import CoverStitch, StitchSettings
from vibe_embroidery.digitize.network import sew_network
from vibe_embroidery.digitize.paths import path_length, points_at, run_stitches
from vibe_embroidery.digitize.satin import SatinParams, satin_polygon

XY = tuple[float, float]

_TACK_INSET = 0.8  # tack-down line inside the edge, mm
_RAW_EDGE_INSET = 1.2  # visible seam if the edge is not covered at all, mm
_BLANKET_SPACING = 2.6
# Embroidery hides an edge that lies at least this far inside of it, mm.
_EDGE_UNDER_STITCHES = 1.0
_ZIGZAG_SPACING = 1.3


def outlines(area: BaseGeometry) -> list[np.ndarray]:
    """All outer and inner outlines of an area as closed lines."""
    return [
        np.asarray(ring.coords)[:, :2]
        for part in shapely.get_parts(area)
        if isinstance(part, Polygon) and not part.is_empty
        for ring in (part.exterior, *part.interiors)
    ]


def placement_line(area: BaseGeometry, start: XY | None) -> list[np.ndarray]:
    return sew_network(outlines(area), 3.0, 1, start)


def tackdown_line(area: BaseGeometry, start: XY | None) -> list[np.ndarray]:
    inner = area.buffer(-_TACK_INSET)
    # Twice around, so that the fabric stays put while it is being cut.
    return sew_network(outlines(inner if not inner.is_empty else area), 2.2, 2, start)


@dataclass(frozen=True, eq=False)
class Above:
    """What lies on top of an applique."""

    pieces: BaseGeometry  # other pieces of fabric
    stitches: BaseGeometry  # dense embroidery, which covers an edge just as well
    borders: BaseGeometry  # where the cover stitches of other pieces hide an edge


def hidden_by_border(area: BaseGeometry, settings: StitchSettings) -> BaseGeometry:
    """Where the cover stitch of a piece also hides the edge of the fabric below."""
    reach = settings.cover_width / 2.0 - _EDGE_UNDER_STITCHES
    if settings.cover is not CoverStitch.SATIN or reach <= 0.0:
        return Polygon()
    return area.buffer(reach)


def visible_edges(area: BaseGeometry, above: Above | None, overlap: float) -> list[np.ndarray]:
    """The parts of the outline that nothing covers later.

    The remaining lines continue under a covering piece for ``overlap`` millimetres.
    """
    rings = outlines(area)
    if above is None:
        return rings
    covered = shapely.union_all(
        [above.pieces.buffer(-overlap), above.stitches.buffer(-_EDGE_UNDER_STITCHES), above.borders]
    )
    if covered.is_empty:
        return rings
    result: list[np.ndarray] = []
    for ring in rings:
        line = LineString(ring)
        if not line.intersects(covered):
            result.append(ring)
            continue
        rest = line.difference(covered)
        merged = shapely.line_merge(rest) if rest.geom_type == "MultiLineString" else rest
        for part in shapely.get_parts(merged):
            if part.geom_type == "LineString" and part.length > 1.0:
                result.append(np.asarray(part.coords)[:, :2])
    return result


def cover_stitches(
    area: BaseGeometry,
    above: Above | None,
    settings: StitchSettings,
    satin: SatinParams,
    start: XY | None,
) -> list[np.ndarray]:
    """Cover the visible edges in the selected style."""
    width = settings.cover_width
    edges = visible_edges(area, above, width / 2.0)
    if settings.cover is CoverStitch.RUN:
        inner = area.buffer(-_RAW_EDGE_INSET)
        lines = visible_edges(inner if not inner.is_empty else area, above, 0.5)
        return sew_network(lines, 2.5, 3, start)
    if settings.cover is CoverStitch.BLANKET:
        return [blanket_stitch(line, area, width) for line in edges]
    if settings.cover is CoverStitch.ZIGZAG:
        satin = SatinParams(
            spacing=_ZIGZAG_SPACING, pull=0.0, min_width=satin.min_width,
            max_width=max(width + 1.0, satin.max_width), underlay=0,
        )  # fmt: skip
    runs: list[np.ndarray] = []
    for line in edges:
        band = LineString(line).buffer(width / 2.0, cap_style="flat", join_style="round")
        for part in shapely.get_parts(band):
            if part.geom_type == "Polygon":
                near = tuple(runs[-1][-1].tolist()) if runs else start
                runs.extend(satin_polygon(part, satin, near))
    return runs


def blanket_stitch(line: np.ndarray, area: BaseGeometry, depth: float) -> np.ndarray:
    """Blanket stitch: along the edge, with a tooth into the fabric at regular intervals."""
    total = path_length(line)
    count = max(2, round(total / _BLANKET_SPACING))
    closed = math.dist(line[0], line[-1]) < 1e-6
    at = np.linspace(0.0, total, count + 1)
    feet = points_at(line, at)
    if closed:
        ahead, behind = points_at(line, (at + 0.6) % total), points_at(line, (at - 0.6) % total)
    else:
        ahead = points_at(line, np.minimum(at + 0.6, total))
        behind = points_at(line, np.maximum(at - 0.6, 0.0))
    along = ahead - behind
    along /= np.maximum(np.hypot(along[:, 0], along[:, 1]), 1e-9)[:, None]
    normals = np.column_stack([-along[:, 1], along[:, 0]])
    inside = prep(area.buffer(0.05))
    result = [feet[:1]]
    for i in range(count + 1):
        if i > 0:
            section = points_at(line, np.linspace(at[i - 1], at[i], 9))
            result.append(run_stitches(section, 3.0)[1:])
        if closed and i == count:
            break
        normal = normals[i]
        probe = feet[i] + 0.3 * normal
        if not inside.contains(Point(float(probe[0]), float(probe[1]))):
            normal = -normal
        result.append(np.array([feet[i] + depth * normal, feet[i]]))
    return np.concatenate(result)
