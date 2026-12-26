"""Load TrueType and OpenType fonts and turn text into outlines."""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

import numpy as np
import shapely
import uharfbuzz as hb
from shapely import affinity
from shapely.geometry import LinearRing, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import polygonize, unary_union

from vibe_embroidery.core.errors import AppError

_EXTENSIONS = {".ttf", ".otf", ".ttc", ".otc"}
_NAME_FAMILY, _NAME_STYLE, _NAME_TYPO_FAMILY, _NAME_TYPO_STYLE = 1, 2, 16, 17


class FontError(AppError):
    """The font cannot be used."""


@dataclass(frozen=True)
class FontInfo:
    """A font that is available for lettering."""

    path: str
    index: int
    family: str
    style: str
    bundled: bool = False

    @property
    def key(self) -> str:
        """Identifies the font in project files, independent of the computer."""
        return f"{self.family}|{self.style}"

    @property
    def label(self) -> str:
        regular = self.style.lower() in ("", "regular", "book", "normal")
        return self.family if regular else f"{self.family} {self.style}"


@dataclass(frozen=True)
class Glyph:
    """An outline with its position on the baseline, in units of the cap height."""

    text: str
    outline: BaseGeometry  # relative to the origin of the glyph, y pointing down
    x: float
    advance: float


class _Pen:
    """Collects flattened contours."""

    def __init__(self, tolerance: float) -> None:
        self.contours: list[list[tuple[float, float]]] = []
        self._tolerance = tolerance

    def moveTo(self, point: tuple[float, float]) -> None:
        self.contours.append([point])

    def lineTo(self, point: tuple[float, float]) -> None:
        self.contours[-1].append(point)

    def curveTo(self, *points: tuple[float, float]) -> None:
        self._bezier([self.contours[-1][-1], *points])

    def qCurveTo(self, *points: tuple[float, float]) -> None:
        # Several control points in a row imply points on the curve between them.
        *controls, end = points
        for i, control in enumerate(controls):
            if i + 1 < len(controls):
                following = controls[i + 1]
                stop = ((control[0] + following[0]) / 2, (control[1] + following[1]) / 2)
            else:
                stop = end
            self._bezier([self.contours[-1][-1], control, stop])

    def closePath(self) -> None:
        pass

    def endPath(self) -> None:
        pass

    def _bezier(self, points: Sequence[tuple[float, float]]) -> None:
        p = np.array(points)
        # The second differences bound the distance between curve and chords.
        bend = np.abs(np.diff(p, n=2, axis=0)).max()
        count = max(1, math.ceil(math.sqrt(bend / self._tolerance)))
        t = np.linspace(0.0, 1.0, count + 1)[1:, None]
        p = p[:, None, :]
        while len(p) > 1:  # de Casteljau for all t at once
            p = p[:-1] * (1 - t) + p[1:] * t
        self.contours[-1].extend(map(tuple, p[0].tolist()))


class Font:
    """A loaded font. Sizes are relative to the height of capital letters."""

    def __init__(self, data: bytes, index: int = 0) -> None:
        try:
            self._face = hb.Face(hb.Blob(data), index)
            self._font = hb.Font(self._face)
        except (hb.HarfBuzzError, ValueError, MemoryError) as error:
            raise FontError("the font cannot be read: {error}", error=error) from error
        if self._face.glyph_count == 0:
            raise FontError("the font contains no glyphs")
        self._outlines: dict[int, BaseGeometry] = {}
        self._unicodes = set(self._face.unicodes)
        self.cap_height = self._measure_cap_height()

    @property
    def family(self) -> str:
        return self._name(_NAME_TYPO_FAMILY) or self._name(_NAME_FAMILY)

    @property
    def style(self) -> str:
        return self._name(_NAME_TYPO_STYLE) or self._name(_NAME_STYLE)

    def _name(self, name_id: int) -> str:
        return (self._face.get_name(name_id) or "").strip()

    def has(self, character: str) -> bool:
        return ord(character) in self._unicodes

    def missing(self, text: str) -> str:
        """The characters of ``text`` that the font does not contain."""
        return "".join(dict.fromkeys(c for c in text if not c.isspace() and not self.has(c)))

    def layout(self, text: str, letter_spacing: float = 0.0, kerning: bool = True) -> list[Glyph]:
        """Place the glyphs of one line of text. All results count in cap heights."""
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(self._font, buffer, {"kern": kerning, "liga": letter_spacing == 0.0})
        glyphs, x = [], 0.0
        scale = 1.0 / self.cap_height
        infos, positions = buffer.glyph_infos, buffer.glyph_positions
        for info, position in zip(infos, positions, strict=True):
            outline = affinity.affine_transform(
                self.outline(info.codepoint),
                [scale, 0, 0, scale, position.x_offset * scale, -position.y_offset * scale],
            )
            advance = position.x_advance * scale
            glyphs.append(Glyph(text[info.cluster : info.cluster + 1], outline, x, advance))
            x += advance + letter_spacing
        return glyphs

    def outline(self, glyph: int) -> BaseGeometry:
        """Outline of a glyph in font units, y pointing down."""
        if glyph not in self._outlines:
            pen = _Pen(self._face.upem * 0.0012)
            self._font.draw_glyph_with_pen(glyph, pen)
            self._outlines[glyph] = area_of_contours(
                [np.array(c) * (1.0, -1.0) for c in pen.contours]
            )
        return self._outlines[glyph]

    def _measure_cap_height(self) -> float:
        for character in "HIEX":
            glyph = self._font.get_nominal_glyph(ord(character))
            if glyph:
                bounds = self.outline(glyph).bounds
                if bounds and bounds[3] - bounds[1] > 0:
                    return float(-bounds[1]) if bounds[1] < 0 else float(bounds[3] - bounds[1])
        return self._face.upem * 0.7


def _winding(contour: np.ndarray, x: float, y: float) -> int:
    """How often a closed contour runs around a point (signed)."""
    a, b = contour, np.roll(contour, -1, axis=0)
    side = (b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (x - a[:, 0]) * (b[:, 1] - a[:, 1])
    up = (a[:, 1] <= y) & (b[:, 1] > y) & (side > 0)
    down = (a[:, 1] > y) & (b[:, 1] <= y) & (side < 0)
    return int(np.count_nonzero(up)) - int(np.count_nonzero(down))


def area_of_contours(contours: Sequence[np.ndarray]) -> BaseGeometry:
    """Area enclosed by contours under the non-zero winding rule, as fonts use it.

    Overlapping contours, common in script and variable fonts, merge correctly.
    """
    usable = [c for c in contours if len(np.unique(c, axis=0)) >= 3]
    if not usable:
        return MultiPolygon()
    lines = unary_union([LinearRing(c) for c in usable])
    faces = []
    for face in polygonize(lines):
        point = face.representative_point()
        if sum(_winding(c, point.x, point.y) for c in usable) != 0:
            faces.append(face)
    merged = unary_union(faces)
    # Rounding in overlapping contours leaves slivers behind.
    smallest = 1e-5 * float(np.ptp(np.concatenate(usable), axis=0).max()) ** 2
    parts = [p for p in shapely.get_parts(merged) if isinstance(p, Polygon) and p.area > smallest]
    return MultiPolygon(parts)


# Finding fonts --------------------------------------------------------------


def _font_directories() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        windows = Path(os.environ.get("WINDIR", "C:/Windows"))
        return [windows / "Fonts", local / "Microsoft" / "Windows" / "Fonts"]
    data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    return [data_home / "fonts", home / ".fonts", Path("/usr/local/share/fonts"),
            Path("/usr/share/fonts")]  # fmt: skip


def _describe(path: Path, bundled: bool) -> Iterator[FontInfo]:
    try:
        blob = hb.Blob.from_file_path(str(path))
        count = hb.Face(blob).count
    except (hb.HarfBuzzError, OSError, ValueError):
        return
    for index in range(max(1, count)):
        face = hb.Face(blob, index)
        if ord("A") not in face.unicodes or not {"glyf", "CFF ", "CFF2"} & set(face.table_tags):
            continue
        family = face.get_name(_NAME_TYPO_FAMILY) or face.get_name(_NAME_FAMILY)
        style = face.get_name(_NAME_TYPO_STYLE) or face.get_name(_NAME_STYLE)
        if family:
            yield FontInfo(str(path), index, family.strip(), (style or "").strip(), bundled)


@lru_cache(maxsize=1)
def bundled_fonts() -> tuple[FontInfo, ...]:
    """The fonts that come with the application."""
    directory = resources.files("vibe_embroidery.lettering") / "data" / "fonts"
    result: list[FontInfo] = []
    with resources.as_file(directory) as folder:
        for path in sorted(Path(folder).glob("*.[to]tf")):
            result.extend(_describe(path, True))
    return tuple(sorted(result, key=lambda f: f.label.lower()))


@lru_cache(maxsize=1)
def system_fonts() -> tuple[FontInfo, ...]:
    """The fonts installed on this computer."""
    found: dict[str, FontInfo] = {}
    for directory in _font_directories():
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if path.suffix.lower() in _EXTENSIONS:
                for info in _describe(path, False):
                    found.setdefault(info.key, info)
    return tuple(sorted(found.values(), key=lambda f: f.label.lower()))


def find_font(key: str) -> FontInfo | None:
    """Find a font by its key, preferring the bundled ones."""
    for info in bundled_fonts():
        if info.key == key:
            return info
    return next((info for info in system_fonts() if info.key == key), None)


@lru_cache(maxsize=32)
def load_font(path: str, index: int = 0) -> Font:
    try:
        return Font(Path(path).read_bytes(), index)
    except OSError as error:
        raise FontError("the font cannot be read: {error}", error=error) from error
