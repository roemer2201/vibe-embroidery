"""Bundled fonts: licences, character set and satin quality of the letters."""

from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely import affinity

from vibe_embroidery.digitize.quality import coverage, thread_area
from vibe_embroidery.digitize.satin import SatinParams, satin_polygon
from vibe_embroidery.lettering.fonts import (
    FontError,
    area_of_contours,
    bundled_fonts,
    find_font,
    load_font,
)

FONTS = bundled_fonts()
UMLAUTS = "\u00c4\u00d6\u00dc\u00e4\u00f6\u00fc\u00df"


def test_fonts_are_bundled_with_their_licences():
    assert len(FONTS) >= 10
    for info in FONTS:
        licence = Path(info.path).with_name(Path(info.path).stem.split("-")[0] + "-OFL.txt")
        text = licence.read_text(encoding="utf-8")
        assert "SIL OPEN FONT LICENSE Version 1.1" in text
        assert text.startswith("Copyright")


@pytest.mark.parametrize("info", FONTS, ids=lambda f: f.label)
def test_fonts_contain_german_letters(info):
    font = load_font(info.path, info.index)
    assert font.missing("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz&" + UMLAUTS) == ""


@pytest.mark.parametrize("info", FONTS, ids=lambda f: f.label)
def test_capital_letters_have_unit_height(info):
    font = load_font(info.path, info.index)
    bounds = font.layout("H")[0].outline.bounds
    assert -bounds[1] == pytest.approx(1.0, abs=0.35)


def test_kerning_moves_letters_together():
    font = load_font(find_font("Playfair Display|Bold").path)
    with_kerning = font.layout("AV")[1].x
    without = font.layout("AV", kerning=False)[1].x
    assert with_kerning < without


def test_letter_spacing():
    font = load_font(FONTS[0].path)
    normal, wide = font.layout("AB"), font.layout("AB", letter_spacing=0.5)
    assert wide[1].x - normal[1].x == pytest.approx(0.5, abs=0.05)


def test_overlapping_contours_merge():
    square = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], dtype=float)
    assert area_of_contours([square, square + 5]).area == pytest.approx(175.0)
    # A contour in the opposite direction cuts a hole.
    hole = np.array([[2, 2], [2, 8], [8, 8], [8, 2]], dtype=float)
    assert area_of_contours([square, hole]).area == pytest.approx(64.0)


def test_unusable_fonts_raise_a_clear_error(tmp_path):
    path = tmp_path / "broken.ttf"
    path.write_bytes(b"not a font")
    with pytest.raises(FontError):
        load_font(str(path))
    with pytest.raises(FontError):
        load_font(str(tmp_path / "missing.ttf"))


@pytest.mark.parametrize("info", FONTS, ids=lambda f: f.label)
def test_satin_letters_are_complete(info):
    """A sample of letters per font, so that all of them together cover the alphabet."""
    font = load_font(info.path, info.index)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789&" + UMLAUTS
    offset = [f.key for f in FONTS].index(info.key)
    letters = alphabet[offset :: len(FONTS)]
    covered = total = outside = 0.0
    for glyph in font.layout(letters, kerning=False):
        for part in shapely.get_parts(glyph.outline):
            area = affinity.scale(part, 20, 20, origin=(0, 0))
            runs = satin_polygon(area, SatinParams())
            share, _ = coverage(area, runs)
            assert share > 0.9, glyph.text
            covered += share * area.area
            total += area.area
            outside += thread_area(runs).difference(area.buffer(0.75)).area
    assert covered / total > 0.985
    assert outside / total < 0.004
