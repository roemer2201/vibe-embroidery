"""Threads, the Janome thread chart and perceptual colour matching."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from pystitch.EmbThreadJef import get_thread_set

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class Thread:
    """A thread colour, optionally with the name and number from a thread chart."""

    rgb: RGB
    name: str = ""
    code: str = ""
    brand: str = ""

    @property
    def hex(self) -> str:
        return "#{:02x}{:02x}{:02x}".format(*self.rgb)

    @staticmethod
    def from_hex(value: str, name: str = "", code: str = "", brand: str = "") -> Thread:
        text = value.removeprefix("#")
        if len(text) == 3:
            text = "".join(c * 2 for c in text)
        if not re.fullmatch("[0-9a-fA-F]{6}", text):
            raise ValueError(f"not a colour: {value!r}")
        rgb = (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        return Thread(rgb, name, code, brand)

    def same_colour(self, other: Thread) -> bool:
        return self.rgb == other.rgb


@lru_cache(maxsize=1)
def janome_chart() -> tuple[Thread, ...]:
    """The Janome chart in JEF order: entry ``i`` has the JEF colour index ``i + 1``."""
    return tuple(
        Thread(
            rgb=(entry.get_red(), entry.get_green(), entry.get_blue()),
            name=entry.description,
            code=entry.catalog_number,
            brand="Janome",
        )
        for entry in get_thread_set()
        if entry is not None
    )


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert sRGB values (0..255, last axis = channel) to CIE L*a*b* (D65)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    to_xyz = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ]
    )
    xyz = linear @ to_xyz.T / np.array([0.95047, 1.0, 1.08883])
    delta = 6.0 / 29.0
    f = np.where(xyz > delta**3, np.cbrt(xyz), xyz / (3 * delta**2) + 4.0 / 29.0)
    lightness = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([lightness, a, b], axis=-1)


def ciede2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """CIEDE2000 colour difference; both arguments broadcast against each other."""
    l1, a1, b1 = np.moveaxis(np.asarray(lab1, dtype=np.float64), -1, 0)
    l2, a2, b2 = np.moveaxis(np.asarray(lab2, dtype=np.float64), -1, 0)
    c_mean = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2.0
    g = 0.5 * (1.0 - np.sqrt(c_mean**7 / (c_mean**7 + 25.0**7)))
    a1p, a2p = (1.0 + g) * a1, (1.0 + g) * a2
    c1p, c2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0

    dl = l2 - l1
    dc = c2p - c1p
    grey = (c1p * c2p) == 0.0
    dh = h2p - h1p
    dh = np.where(dh > 180.0, dh - 360.0, np.where(dh < -180.0, dh + 360.0, dh))
    dh = np.where(grey, 0.0, dh)
    dhp = 2.0 * np.sqrt(c1p * c2p) * np.sin(np.radians(dh) / 2.0)

    l_mean = (l1 + l2) / 2.0
    cp_mean = (c1p + c2p) / 2.0
    h_sum = h1p + h2p
    h_mean = np.where(
        np.abs(h1p - h2p) <= 180.0,
        h_sum / 2.0,
        np.where(h_sum < 360.0, (h_sum + 360.0) / 2.0, (h_sum - 360.0) / 2.0),
    )
    h_mean = np.where(grey, h_sum, h_mean)
    t = (
        1.0
        - 0.17 * np.cos(np.radians(h_mean - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * h_mean))
        + 0.32 * np.cos(np.radians(3.0 * h_mean + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * h_mean - 63.0))
    )
    d_theta = 30.0 * np.exp(-(((h_mean - 275.0) / 25.0) ** 2))
    r_c = 2.0 * np.sqrt(cp_mean**7 / (cp_mean**7 + 25.0**7))
    s_l = 1.0 + 0.015 * (l_mean - 50.0) ** 2 / np.sqrt(20.0 + (l_mean - 50.0) ** 2)
    s_c = 1.0 + 0.045 * cp_mean
    s_h = 1.0 + 0.015 * cp_mean * t
    r_t = -np.sin(np.radians(2.0 * d_theta)) * r_c
    return np.sqrt(
        (dl / s_l) ** 2 + (dc / s_c) ** 2 + (dhp / s_h) ** 2 + r_t * (dc / s_c) * (dhp / s_h)
    )


@lru_cache(maxsize=1)
def _janome_lab() -> np.ndarray:
    return srgb_to_lab(np.array([t.rgb for t in janome_chart()]))


def nearest_thread(rgb: RGB, exclude: Sequence[Thread] = ()) -> Thread:
    """The Janome thread that looks most similar to ``rgb``."""
    distance = ciede2000(srgb_to_lab(np.array(rgb)), _janome_lab())
    chart = janome_chart()
    for thread in exclude:
        if thread in chart:
            distance[chart.index(thread)] = np.inf
    return chart[int(np.argmin(distance))]


def match_threads(colours: Sequence[RGB]) -> list[Thread]:
    """Match several colours at once, giving different colours different threads.

    Two similar shades would otherwise often end up on the same thread, and the
    difference between them would disappear from the embroidery.
    """
    chart = janome_chart()
    if not colours:
        return []
    lab = srgb_to_lab(np.array(colours, dtype=np.float64))
    distance = ciede2000(lab[:, None, :], _janome_lab()[None, :, :])
    result: list[Thread | None] = [None] * len(colours)
    used: dict[int, int] = {}
    # Best matches first, so the clearest assignments are never displaced.
    best = distance.min(axis=1)
    for i in np.argsort(best, kind="stable"):
        for j in np.argsort(distance[i], kind="stable"):
            # Compare every alternative with the best match, including the first
            # available thread if several nearer ones are already in use.
            if distance[i, j] > best[i] + 12.0:
                break
            other = used.get(int(j))
            if other is None or tuple(colours[other]) == tuple(colours[i]):
                used.setdefault(int(j), int(i))
                result[i] = chart[int(j)]
                break
        if result[i] is None:
            result[i] = chart[int(np.argmin(distance[i]))]
    return [t for t in result if t is not None]


# Distinct, readable colours for files that carry no colour information (DST).
_DEFAULT_CODES = (
    "207", "225", "206", "239", "208", "203",
    "249", "201", "214", "002", "222", "221",
)  # fmt: skip


def default_threads(count: int) -> list[Thread]:
    """Placeholder threads for designs without colour information."""
    by_code = {t.code: t for t in janome_chart()}
    return [by_code[_DEFAULT_CODES[i % len(_DEFAULT_CODES)]] for i in range(count)]


def relative_luminance(rgb: RGB) -> float:
    """Perceived brightness between 0 (black) and 1 (white)."""
    return float(srgb_to_lab(np.array(rgb))[0]) / 100.0
