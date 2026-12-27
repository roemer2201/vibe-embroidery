"""Monograms and lettering: from text and options to design elements."""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import MultiLineString
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.elements import ShapeElement, StitchSettings, StitchType
from vibe_embroidery.core.errors import AppError
from vibe_embroidery.core.threads import Thread, janome_chart
from vibe_embroidery.lettering.envelope import Cell, diamond_cells, round_cells
from vibe_embroidery.lettering.fonts import Font, FontError, bundled_fonts, find_font, load_font
from vibe_embroidery.lettering.frames import FrameShape, make_frame

RECIPE_TYPE = "monogram"
_RECIPE_VERSION = 1

# Letters with wider strokes are filled and get a satin border, mm.
_WIDEST_SATIN = 8.0


class Layout(enum.Enum):
    """Arrangement of the letters."""

    LINE = "line"  # any text side by side
    ARC = "arc"  # any text along a circle
    CLASSIC = "classic"  # three letters, the middle one larger
    ROUND = "round"  # three letters that form a circle
    DIAMOND = "diamond"  # three letters that form a diamond
    OVERLAP = "overlap"  # two or three letters, each partly behind the next


THREE_LETTERS = (Layout.CLASSIC, Layout.ROUND, Layout.DIAMOND)


class LetterStyle(enum.Enum):
    """How the letters are sewn."""

    AUTO = "auto"  # satin, for very wide strokes rows with a satin border
    SATIN = "satin"
    FILL_SATIN = "fill_satin"
    FILL = "fill"
    BORDER = "border"
    APPLIQUE = "applique"


class FrameStyle(enum.Enum):
    SATIN = "satin"
    RUN = "run"


class MonogramError(AppError):
    """The text cannot be set with these options."""


def _default_thread(code: str) -> Thread:
    return next(t for t in janome_chart() if t.code == code)


@dataclass(frozen=True)
class MonogramSpec:
    """Everything that defines a monogram. Sizes are in millimetres."""

    text: str = "ABC"
    layout: Layout = Layout.CLASSIC
    font: str = ""  # FontInfo.key, empty = first bundled font
    size: float = 50.0  # height of the (largest) letters, or of the round/diamond shape
    letter_spacing: float = 0.0  # share of the letter height
    arc_radius: float = 60.0
    arc_below: bool = False  # text along the lower side of the circle
    style: LetterStyle = LetterStyle.AUTO
    # One thread for all letters, or one per letter
    threads: tuple[Thread, ...] = field(default_factory=lambda: (_default_thread("207"),))
    patch: str = "#d9c7a8"  # fabric colour for applique letters
    frame: FrameShape = FrameShape.NONE
    frame_style: FrameStyle = FrameStyle.SATIN
    frame_width: float = 2.0
    frame_padding: float = 5.0
    frame_thread: Thread = field(default_factory=lambda: _default_thread("207"))


# Recipes for project files ---------------------------------------------------------


def spec_to_recipe(spec: MonogramSpec) -> dict[str, Any]:
    """Plain data from which the monogram can be rebuilt."""
    data = asdict(spec)
    for name in ("layout", "style", "frame", "frame_style"):
        data[name] = getattr(spec, name).value
    data["threads"] = [asdict(t) for t in spec.threads]
    data["frame_thread"] = asdict(spec.frame_thread)
    return {"type": RECIPE_TYPE, "version": _RECIPE_VERSION, **data}


def spec_from_recipe(recipe: Mapping[str, Any]) -> MonogramSpec:
    known = set(MonogramSpec.__dataclass_fields__)
    values = {k: v for k, v in recipe.items() if k in known}

    def thread(data: Mapping[str, Any]) -> Thread:
        r, g, b = data["rgb"]
        return Thread((int(r), int(g), int(b)), data["name"], data["code"], data["brand"])

    values["layout"] = Layout(values["layout"])
    values["style"] = LetterStyle(values["style"])
    values["frame"] = FrameShape(values["frame"])
    values["frame_style"] = FrameStyle(values["frame_style"])
    values["threads"] = tuple(thread(t) for t in values["threads"])
    values["frame_thread"] = thread(values["frame_thread"])
    return MonogramSpec(**values)


def is_monogram(recipe: Mapping[str, Any] | None) -> bool:
    return recipe is not None and recipe.get("type") == RECIPE_TYPE


# Building -----------------------------------------------------------------------------


def build_monogram(spec: MonogramSpec) -> list[ShapeElement]:
    """Create the elements of a monogram, centred on the origin."""
    font = _load(spec)
    text = spec.text.strip() if spec.layout in (Layout.LINE, Layout.ARC) else _letters(spec)
    if not text:
        raise MonogramError("the text is empty")
    missing = font.missing(text)
    if missing:
        raise MonogramError("the font has no characters for: {letters}", letters=missing)
    if spec.size <= 0:
        raise MonogramError("the size must be positive")

    pieces = _arrange(spec, font, text)
    pieces = [(name, outline) for name, outline in pieces if not outline.is_empty]
    if not pieces:
        raise MonogramError("the text contains no visible characters")
    content = shapely.union_all([outline for _, outline in pieces])
    low_x, low_y, high_x, high_y = content.bounds
    shift = (-(low_x + high_x) / 2.0, -(low_y + high_y) / 2.0)
    if spec.layout in (Layout.ROUND, Layout.DIAMOND):
        shift = (0.0, 0.0)  # already centred, even if a letter does not fill its cell

    elements = []
    for number, (name, outline) in enumerate(pieces):
        thread = spec.threads[min(number, len(spec.threads) - 1)]
        moved = affinity.translate(outline, *shift)
        elements.append(
            ShapeElement(moved, thread, _letter_settings(spec, moved), name, patch=spec.patch)
        )
    frame = make_frame(
        spec.frame, affinity.translate(content, *shift), spec.frame_padding, spec.frame_width
    )
    return [*elements, *_frame_elements(spec, frame.lines, frame.areas)]


def _load(spec: MonogramSpec) -> Font:
    info = find_font(spec.font) if spec.font else bundled_fonts()[0]
    if info is None:
        name = spec.font.replace("|", " ")
        raise MonogramError("the font is not installed: {name}", name=name)
    try:
        return load_font(info.path, info.index)
    except FontError as error:
        raise MonogramError(error.template, **error.values) from error


def _letters(spec: MonogramSpec) -> str:
    letters = "".join(c for c in spec.text if not c.isspace())
    if spec.layout in THREE_LETTERS and len(letters) != 3:
        raise MonogramError("this layout needs exactly three letters")
    if spec.layout is Layout.OVERLAP and not 2 <= len(letters) <= 3:
        raise MonogramError("this layout needs two or three letters")
    return letters


def _glyph(font: Font, letter: str) -> BaseGeometry:
    """Outline of a single letter, one cap height tall, starting at x = 0."""
    outline = font.layout(letter)[0].outline
    return affinity.translate(outline, -outline.bounds[0], 0.0)


def _arrange(spec: MonogramSpec, font: Font, text: str) -> list[tuple[str, BaseGeometry]]:
    """Outlines with names, in sewing order."""
    if spec.layout is Layout.LINE:
        return _coloured(spec, _line(spec, font, text), text)
    if spec.layout is Layout.ARC:
        return _coloured(spec, _arc(spec, font, text), text)
    glyphs = [_glyph(font, letter) for letter in text]
    if spec.layout is Layout.CLASSIC:
        return list(zip(text, _classic(spec, glyphs), strict=True))
    if spec.layout is Layout.OVERLAP:
        return list(zip(text, _overlap(spec, glyphs), strict=True))
    radius = spec.size / 2.0
    gap = max(1.0, (0.025 + 0.25 * max(spec.letter_spacing, 0.0)) * spec.size)
    cells: list[Cell]
    if spec.layout is Layout.ROUND:
        cells = round_cells(radius, gap)
    else:
        cells = diamond_cells(1.05 * radius, radius, gap)
    return [
        (name, cell.place(glyph)) for name, cell, glyph in zip(text, cells, glyphs, strict=True)
    ]


def _coloured(
    spec: MonogramSpec, outlines: list[BaseGeometry], text: str
) -> list[tuple[str, BaseGeometry]]:
    """Merge letters of the same colour: connected scripts are then sewn in one go."""
    if len(spec.threads) <= 1:
        return [(text, shapely.union_all(outlines))]
    return list(zip([c for c in text if not c.isspace()], outlines, strict=False))


def _line(spec: MonogramSpec, font: Font, text: str) -> list[BaseGeometry]:
    size = spec.size
    return [
        affinity.affine_transform(g.outline, [size, 0, 0, size, g.x * size, 0])
        for g in font.layout(text, spec.letter_spacing)
        if not g.outline.is_empty
    ]


def _arc(spec: MonogramSpec, font: Font, text: str) -> list[BaseGeometry]:
    glyphs = font.layout(text, spec.letter_spacing)
    size = spec.size
    length = sum(g.advance for g in glyphs) + spec.letter_spacing * (len(glyphs) - 1)
    radius = max(spec.arc_radius, size)
    # Letters below the circle stand on its outside, so the baseline is farther away.
    baseline = radius + size if spec.arc_below else radius
    if length * size > 1.9 * math.pi * baseline:
        raise MonogramError("the text is too long for this radius")
    result = []
    for glyph in glyphs:
        if glyph.outline.is_empty:
            continue
        middle = glyph.x + glyph.advance / 2.0
        angle = math.degrees((middle - length / 2.0) * size / baseline)
        moved = affinity.affine_transform(
            glyph.outline, [size, 0, 0, size, -glyph.advance / 2.0 * size, 0]
        )
        if spec.arc_below:
            moved = affinity.translate(moved, 0.0, baseline)
            result.append(affinity.rotate(moved, -angle, origin=(0, 0)))
        else:
            moved = affinity.translate(moved, 0.0, -baseline)
            result.append(affinity.rotate(moved, angle, origin=(0, 0)))
    return result


def _classic(spec: MonogramSpec, glyphs: list[BaseGeometry]) -> list[BaseGeometry]:
    """Smaller letters beside a large one, all centred on the same height."""
    share = 0.62
    gap = (0.08 + spec.letter_spacing) * spec.size
    result = []
    x = 0.0
    for number, glyph in enumerate(glyphs):
        size = spec.size * (1.0 if number == 1 else share)
        scaled = affinity.scale(glyph, size, size, origin=(0, 0))
        # Centre the capital height; descenders of swashes may hang below.
        moved = affinity.translate(scaled, x - scaled.bounds[0], size / 2.0)
        result.append(moved)
        x = moved.bounds[2] + gap
    return result


def _overlap(spec: MonogramSpec, glyphs: list[BaseGeometry]) -> list[BaseGeometry]:
    """Each letter lies partly on top of the previous one, with a narrow gap around it."""
    size = spec.size / (1.0 + 0.24 * (len(glyphs) - 1))
    placed = []
    x = 0.0
    for number, glyph in enumerate(glyphs):
        scaled = affinity.scale(glyph, size, size, origin=(0, 0))
        placed.append(affinity.translate(scaled, x, 0.24 * number * size))
        x += (0.58 + spec.letter_spacing) * scaled.bounds[2]
    result = []
    for number, outline in enumerate(placed):
        above = placed[number + 1 :]
        if above:
            outline = outline.difference(shapely.union_all(above).buffer(0.7))
            # Drop crumbs that would hardly be recognisable as part of the letter.
            parts = [p for p in shapely.get_parts(outline) if not p.buffer(-0.35).is_empty]
            outline = shapely.union_all(parts)
        result.append(outline)
    return result


def _letter_settings(spec: MonogramSpec, outline: BaseGeometry) -> StitchSettings:
    # Small letters need less underlay; the limits follow the Wilcom documentation.
    height = outline.bounds[3] - outline.bounds[1]
    underlay = 0 if height < 5.0 else 1 if height <= 10.0 else None
    style = spec.style
    if style is LetterStyle.AUTO:
        wide = not outline.buffer(-_WIDEST_SATIN / 2.0).is_empty
        style = LetterStyle.FILL_SATIN if wide else LetterStyle.SATIN
    kinds = {
        LetterStyle.SATIN: StitchType.SATIN,
        LetterStyle.FILL_SATIN: StitchType.FILL_SATIN,
        LetterStyle.FILL: StitchType.FILL,
        LetterStyle.BORDER: StitchType.BORDER,
        LetterStyle.APPLIQUE: StitchType.APPLIQUE,
    }
    border = float(np.clip(0.035 * height, 1.2, 3.0))
    return StitchSettings(kinds[style], underlay=underlay, line_width=border, cover_width=3.0)


def _frame_elements(
    spec: MonogramSpec, lines: tuple[Any, ...], areas: BaseGeometry
) -> list[ShapeElement]:
    elements = []
    if lines:
        if spec.frame_style is FrameStyle.RUN:
            settings = StitchSettings(StitchType.RUN, run_passes=3)
        else:
            settings = StitchSettings(StitchType.SATIN, line_width=spec.frame_width)
        elements.append(ShapeElement(MultiLineString(lines), spec.frame_thread, settings, "Frame"))
    if not areas.is_empty:
        elements.append(
            ShapeElement(areas, spec.frame_thread, StitchSettings(StitchType.SATIN), "Frame")
        )
    return elements
