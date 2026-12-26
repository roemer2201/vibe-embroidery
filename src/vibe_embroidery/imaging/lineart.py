"""Convert line drawings: find the lines and sew along their middle."""

from __future__ import annotations

import enum
from dataclasses import dataclass

import numpy as np
import shapely
from PIL import Image
from scipy import ndimage
from shapely.geometry import MultiLineString, Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.elements import ShapeElement, StitchSettings, StitchType
from vibe_embroidery.core.threads import Thread, nearest_thread, srgb_to_lab
from vibe_embroidery.imaging.loader import Picture
from vibe_embroidery.imaging.segment import remove_small, working_image
from vibe_embroidery.imaging.shapes import (
    centre_lines,
    narrower_than,
    polygons,
    split_by_width,
)
from vibe_embroidery.imaging.vectorize import trace_areas


class LineStyle(enum.Enum):
    """How the lines are sewn."""

    RUN = "run"  # running stitch, one to three passes
    SATIN = "satin"  # satin in a fixed width
    MEASURED = "measured"  # satin as wide as the line in the picture


@dataclass(frozen=True)
class LineOptions:
    threshold: int = 0  # -50 (fewer lines) .. 50 (more lines), relative to automatic
    invert: bool = False  # light lines on a dark background
    min_area: float = 0.6  # smaller specks are ignored, mm2
    style: LineStyle = LineStyle.RUN
    passes: int = 2
    line_width: float = 1.5  # for satin in a fixed width
    # Parts wider than this are filled instead of traced, 0 = relative to the lines
    thick_width: float = 0.0


@dataclass(frozen=True, eq=False)
class LineTracing:
    """The dark parts of a drawing."""

    mask: np.ndarray
    ink: BaseGeometry  # millimetres, origin in the middle
    thread: Thread  # proposal, matching the colour of the lines
    width: float
    height: float


def trace_lines(picture: Picture, width_mm: float, options: LineOptions) -> LineTracing:
    """Separate the lines of a drawing from its background."""
    pixels, resolution = working_image(picture, width_mm)
    alpha = pixels[..., 3:] / 255.0
    paper = np.where(options.invert, 0.0, 255.0)
    rgb = pixels[..., :3] * alpha + paper * (1.0 - alpha)
    lightness = srgb_to_lab(rgb)[..., 0]
    if options.invert:
        lightness = 100.0 - lightness
    lightness = _flatten(lightness)
    grain = max(1.0, resolution * width_mm / picture.width)
    lightness = ndimage.gaussian_filter(lightness, 0.35 * grain)
    limit = _otsu(lightness) + 0.5 * options.threshold
    mask = lightness < limit
    labels = remove_small(
        np.where(mask, 0, -1).astype(np.int16), max(1.0, options.min_area * resolution**2)
    )
    mask = labels == 0
    ink = trace_areas(labels, resolution, grain, 1)[0]
    thread = nearest_thread((0, 0, 0))
    if mask.any():
        # The darkest part of the lines shows their colour best, edges are blended.
        dark = mask & (lightness <= np.percentile(lightness[mask], 40))
        r, g, b = np.median(rgb[dark], axis=0)
        thread = nearest_thread((int(r), int(g), int(b)))
    height = width_mm * picture.height / picture.width
    return LineTracing(mask, ink, thread, width_mm, height)


def looks_like_drawing(picture: Picture) -> bool:
    """Guess whether a picture consists of thin dark lines on a light background."""
    image = picture.image()
    image.thumbnail((400, 400), Image.Resampling.BOX)
    pixels = np.asarray(image, dtype=float)
    alpha = pixels[..., 3:] / 255.0
    lab = srgb_to_lab(pixels[..., :3] * alpha + 255.0 * (1.0 - alpha))
    colourful = np.hypot(lab[..., 1], lab[..., 2]) > 18.0
    dark = lab[..., 0] < 60.0
    if colourful.mean() > 0.01 or not 0.002 < dark.mean() < 0.35:
        return False
    # Lines disappear when their edges are removed, solid areas do not.
    core = ndimage.binary_erosion(dark, iterations=max(2, round(0.012 * max(dark.shape))))
    return bool(core.sum() < 0.12 * dark.sum())


def _flatten(lightness: np.ndarray) -> np.ndarray:
    """Remove shadows and uneven lighting, as in photographed drawings."""
    height, width = lightness.shape
    factor = max(1, round(max(height, width) / 100))
    small = np.asarray(
        Image.fromarray(lightness.astype(np.float32)).resize(
            (max(1, width // factor), max(1, height // factor)), Image.Resampling.BOX
        )
    )
    paper = ndimage.maximum_filter(small, size=15)
    paper = ndimage.gaussian_filter(paper, 6)
    background = np.asarray(
        Image.fromarray(paper.astype(np.float32)).resize((width, height), Image.Resampling.BICUBIC)
    )
    return np.clip(lightness / np.maximum(background, 20.0), 0.0, 1.0) * 100.0


def _otsu(values: np.ndarray) -> float:
    """The threshold that separates two groups of brightness best."""
    counts, edges = np.histogram(values, bins=200, range=(0.0, 100.0))
    middle = (edges[:-1] + edges[1:]) / 2.0
    below = np.cumsum(counts)
    above = below[-1] - below
    total = np.cumsum(counts * middle)
    with np.errstate(divide="ignore", invalid="ignore"):
        spread = below * above * (total / below - (total[-1] - total) / above) ** 2
    spread = np.nan_to_num(spread)
    # Take the middle of a plateau, which clean drawings always have.
    best = np.flatnonzero(spread >= spread.max() * 0.999)
    return float((edges[best[0] + 1] + edges[best[-1] + 1]) / 2.0)


def typical_width(ink: BaseGeometry) -> float:
    """Average line width: an area of long lines has two edges per line."""
    return 2.0 * ink.area / max(ink.length, 1e-9)


def _is_junction(part: Polygon, area: Polygon, limit: float) -> bool:
    """True for a thick spot where lines meet at a small angle: it is still a line.

    A dot that stands on its own, or a really wide part, is meant as a solid area.
    """
    small = part.area < min(3.0 * limit**2, 0.5 * area.area)
    return small and narrower_than(part, 1.6 * limit)


def build_line_elements(
    tracing: LineTracing, thread: Thread, options: LineOptions
) -> list[ShapeElement]:
    """Create the elements for a line drawing."""
    solid: list[BaseGeometry] = []
    thin: list[BaseGeometry] = []
    limit = options.thick_width or max(3.0, 1.9 * typical_width(tracing.ink))
    for area in polygons(tracing.ink, 0.05):
        body, narrow = split_by_width(area, limit)
        parts = polygons(body)
        real = [p for p in parts if not _is_junction(p, area, limit)]
        if len(real) < len(parts):
            narrow = area.difference(shapely.union_all(real))
        solid.extend(real)
        if not narrow.is_empty:
            thin.append(narrow)
    elements = []
    if solid:
        wide = [a for a in solid if not narrower_than(a, 7.0)]
        medium = [a for a in solid if narrower_than(a, 7.0)]
        for areas, kind in ((wide, StitchType.FILL), (medium, StitchType.SATIN)):
            if areas:
                elements.append(
                    ShapeElement(
                        shapely.union_all(areas), thread, StitchSettings(kind), thread.name
                    )
                )
    if not thin:
        return elements
    if options.style is LineStyle.MEASURED:
        settings = StitchSettings(StitchType.SATIN, min_width=0.8)
        elements.append(ShapeElement(shapely.union_all(thin), thread, settings, thread.name))
        return elements
    lines = [
        line for part in thin for area in polygons(part) for line in centre_lines(area)
        if len(line) > 1
    ]  # fmt: skip
    if lines:
        kind = StitchType.RUN if options.style is LineStyle.RUN else StitchType.SATIN
        settings = StitchSettings(
            kind, run_length=2.2, run_passes=options.passes, line_width=options.line_width
        )
        elements.append(ShapeElement(MultiLineString(lines), thread, settings, thread.name))
    return elements
