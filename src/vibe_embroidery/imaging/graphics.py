"""Convert logos, clip art and similar pictures into embroidery elements.

The work is split in two, so that the user can decide in between: ``trace_graphic``
separates the colours and proposes what to do with each of them, ``build_elements``
turns the final choices into shapes with suitable stitches, in a sensible order.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import shapely
from shapely.geometry import MultiLineString, Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.elements import CoverStitch, ShapeElement, StitchSettings, StitchType
from vibe_embroidery.core.threads import RGB, Thread, match_threads
from vibe_embroidery.imaging.loader import Picture
from vibe_embroidery.imaging.segment import Segmentation, segment
from vibe_embroidery.imaging.shapes import (
    centre_lines,
    extend_under,
    narrower_than,
    polygons,
    split_by_width,
)
from vibe_embroidery.imaging.vectorize import trace_areas

# Areas narrower than this are sewn as a line, mm.
_LINE_WIDTH = 0.7
# Smallest piece of fabric that can reasonably be cut and sewn on, mm and mm2.
APPLIQUE_WIDTH = 12.0
APPLIQUE_AREA = 300.0
# How far embroidery reaches under the border of the piece above, mm.
_UNDER_BORDER = 0.7


class Use(enum.Enum):
    """What happens to the areas of one colour."""

    EMBROIDER = "embroider"
    APPLIQUE = "applique"
    SKIP = "skip"


@dataclass(frozen=True, eq=False)
class ColourArea:
    """All areas of one colour in a picture."""

    rgb: RGB
    geometry: BaseGeometry  # millimetres, origin in the middle of the picture
    thread: Thread  # proposed thread
    use: Use  # proposed use


@dataclass(frozen=True, eq=False)
class Tracing:
    """A picture separated into colours."""

    areas: tuple[ColourArea, ...]
    width: float
    height: float
    segmentation: Segmentation


@dataclass(frozen=True)
class Choice:
    """The decision of the user for one colour."""

    use: Use
    thread: Thread


@dataclass(frozen=True)
class GraphicOptions:
    """Settings for turning colours into stitches."""

    satin_width: float = 6.0  # areas up to this width become satin columns
    overlap: float = 0.5  # how far areas reach under their neighbours, mm
    cover: CoverStitch = CoverStitch.SATIN
    cover_width: float = 3.5
    trim_in_place: bool = True


def trace_graphic(
    picture: Picture,
    width_mm: float,
    colours: int = 0,
    smoothing: int = 1,
    min_area: float = 1.5,
    applique: bool = False,
) -> Tracing:
    """Separate a picture into areas of one colour.

    With ``applique``, large areas are proposed as pieces of fabric.
    """
    result = segment(picture, width_mm, colours, smoothing, min_area)
    grain = max(1.0, result.resolution * width_mm / picture.width)
    outlines = trace_areas(result.labels, result.resolution, grain, len(result.palette))
    threads = match_threads(result.palette)
    areas = []
    for number, (rgb, outline, thread) in enumerate(
        zip(result.palette, outlines, threads, strict=True)
    ):
        use = Use.EMBROIDER
        if number == result.background:
            use = Use.SKIP
        elif applique and suits_applique(outline):
            use = Use.APPLIQUE
        areas.append(ColourArea(rgb, outline, thread, use))
    height = width_mm * picture.height / picture.width
    return Tracing(tuple(areas), width_mm, height, result)


def suits_applique(geometry: BaseGeometry) -> bool:
    """True if the main part of the area is large enough for a piece of fabric."""
    largest = max(polygons(geometry), key=lambda p: p.area, default=None)
    return (
        largest is not None
        and largest.area >= APPLIQUE_AREA
        and not narrower_than(largest, APPLIQUE_WIDTH)
    )


def build_elements(
    tracing: Tracing, choices: Sequence[Choice], options: GraphicOptions | None = None
) -> list[ShapeElement]:
    """Create the elements for the chosen colours in sewing order."""
    options = options or GraphicOptions()
    pairs = list(zip(tracing.areas, choices, strict=True))
    pieces = [(a, c) for a, c in pairs if c.use is Use.APPLIQUE and not a.geometry.is_empty]
    sewn = [(a, c) for a, c in pairs if c.use is Use.EMBROIDER and not a.geometry.is_empty]
    # From back to front: whatever surrounds other areas has the larger outline.
    pieces.sort(key=lambda pair: -_outline_area(pair[0].geometry))
    sewn = _merge_threads(sewn)
    sewn.sort(key=lambda pair: _sewing_rank(pair[0].geometry, options.satin_width))

    elements: list[ShapeElement] = []
    later = [a.geometry for a, _ in pieces] + [a.geometry for a, _ in sewn]
    stitches = shapely.union_all([a.geometry for a, _ in sewn])
    for number, (area, choice) in enumerate(pieces):
        fabric = shapely.union_all([a.geometry for a, _ in pieces[number + 1 :]])
        elements.extend(_applique_elements(area, choice, fabric, stitches, options))
    for number, (area, choice) in enumerate(sewn, start=len(pieces)):
        above = shapely.union_all(later[number + 1 :])
        elements.extend(_sewn_elements(area.geometry, choice.thread, above, options))
    return elements


def _outline_area(geometry: BaseGeometry) -> float:
    return sum(Polygon(p.exterior).area for p in polygons(geometry))


def _sewing_rank(geometry: BaseGeometry, satin_width: float) -> tuple[int, float]:
    """Large areas first, colours that consist of thin parts only last."""
    wide = sum(p.area for p in polygons(geometry) if not narrower_than(p, satin_width))
    return (0, -wide) if wide > 0 else (1, -geometry.area)


def _merge_threads(pairs: list[tuple[ColourArea, Choice]]) -> list[tuple[ColourArea, Choice]]:
    """Treat colours that share a thread as one."""
    merged: dict[RGB, tuple[ColourArea, Choice]] = {}
    for area, choice in pairs:
        known = merged.get(choice.thread.rgb)
        if known is None:
            merged[choice.thread.rgb] = (area, choice)
        else:
            both = shapely.union_all([known[0].geometry, area.geometry])
            merged[choice.thread.rgb] = (
                ColourArea(known[0].rgb, both, known[0].thread, known[0].use),
                known[1],
            )
    return list(merged.values())


def _applique_elements(
    area: ColourArea,
    choice: Choice,
    fabric: BaseGeometry,
    stitches: BaseGeometry,
    options: GraphicOptions,
) -> list[ShapeElement]:
    """One element for all fabric pieces of a colour, small leftovers as embroidery."""
    large = [p for p in polygons(area.geometry) if not narrower_than(p, 2.0 * options.cover_width)]
    elements: list[ShapeElement] = []
    if large:
        # Under other fabric, the edge needs room for the tack-down line. Under stitches
        # it should end below their middle, but clear of their far side.
        body = shapely.union_all(large)
        piece = extend_under(body, fabric, max(4.0, options.cover_width), math.inf)
        everything = shapely.union_all([body, fabric, stitches])
        room = shapely.union_all([body, everything.buffer(-1.2)])
        piece = extend_under(piece, stitches.intersection(room), 2.0, math.inf)
        # Holes that will be covered completely need not be cut out.
        geometry = extend_under(piece, shapely.union_all([fabric, stitches]), 0.0, math.inf)
        settings = StitchSettings(
            StitchType.APPLIQUE,
            cover=options.cover,
            cover_width=options.cover_width,
            trim_in_place=options.trim_in_place,
        )
        colour = "#{:02x}{:02x}{:02x}".format(*area.rgb)
        elements.append(
            ShapeElement(geometry, choice.thread, settings, choice.thread.name, patch=colour)
        )
    small = [p for p in polygons(area.geometry) if narrower_than(p, 2.0 * options.cover_width)]
    if small:
        rest = shapely.union_all(small)
        above = shapely.union_all([fabric, stitches])
        if options.cover is CoverStitch.SATIN:
            # The next piece gets a dense border. Stitches need only just reach under it.
            above = stitches
            rest = rest.difference(fabric.buffer(options.cover_width / 2.0 - _UNDER_BORDER))
        narrow = replace(options, satin_width=max(options.satin_width, 2.0 * options.cover_width))
        elements.extend(_sewn_elements(rest, choice.thread, above, narrow))
    return elements


def _sewn_elements(
    geometry: BaseGeometry, thread: Thread, above: BaseGeometry, options: GraphicOptions
) -> list[ShapeElement]:
    """Choose fill, satin or running stitch for the areas of one colour."""
    wide: list[BaseGeometry] = []
    thin: list[BaseGeometry] = []
    lines = []
    for area in polygons(geometry, 0.05):
        if narrower_than(area, _LINE_WIDTH):
            lines.extend(centre_lines(area))
            continue
        body, narrow = split_by_width(area, options.satin_width)
        if not body.is_empty:
            wide.append(body)
        if not narrow.is_empty:
            thin.append(narrow)
    elements = []
    if wide:
        fill = extend_under(shapely.union_all(wide), above, options.overlap, 20.0)
        elements.append(ShapeElement(fill, thread, StitchSettings(StitchType.FILL), thread.name))
    if thin:
        satin = shapely.union_all(thin)
        elements.append(ShapeElement(satin, thread, StitchSettings(StitchType.SATIN), thread.name))
    usable = [line for line in lines if len(line) > 1]
    if usable:
        settings = StitchSettings(StitchType.RUN, run_length=2.0, run_passes=3)
        elements.append(ShapeElement(MultiLineString(usable), thread, settings, thread.name))
    return elements
