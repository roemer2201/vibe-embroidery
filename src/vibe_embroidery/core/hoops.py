"""Embroidery hoops with their JEF hoop codes.

JEF files name the intended hoop by a number. Janome never published the list.
Only the codes 0 to 4 are known from reverse engineering, see docs/PLANUNG.md.
Hoops without a documented code have ``jef_code = None``; the user can teach the
application the missing codes from existing files (see core/config.py).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Hoop:
    """A hoop with its usable stitch field in millimetres."""

    id: str
    name: str
    width: float
    height: float
    jef_code: int | None = None

    @property
    def label(self) -> str:
        return f"{self.name} ({self.width:g} x {self.height:g} mm)"

    def fits(self, width: float, height: float, tolerance: float = 0.05) -> bool:
        return width <= self.width + tolerance and height <= self.height + tolerance


HOOPS: tuple[Hoop, ...] = (
    # Memory Craft 550E, supplied and optional hoops
    Hoop("SQ14b", "SQ14b", 140, 140),
    Hoop("RE20b", "RE20b", 140, 200, jef_code=2),
    Hoop("SQ20b", "SQ20b", 200, 200, jef_code=4),
    Hoop("RE28b", "RE28b", 200, 280),
    Hoop("RE36b", "RE36b", 200, 360),
    Hoop("RE10b", "RE10b", 100, 40),
    # Published in inches only (1.5 x 3.5 and 7.2 x 7.2), converted and rounded down.
    Hoop("HH10b", "HH10b", 38, 88),
    Hoop("ASQ18b", "ASQ18b", 182, 182),
    # Older Janome and Elna machines
    Hoop("A", "A", 126, 110, jef_code=3),
    Hoop("B", "B", 140, 200, jef_code=2),
    Hoop("C", "C", 50, 50, jef_code=1),
    # Multi needle machines (MB-4, MB-7)
    Hoop("MB_M1", "MB M1", 240, 200),
)

DEFAULT_HOOP_ID = "SQ20b"
_CUSTOM_PREFIX = "custom:"


def custom_hoop(width: float, height: float) -> Hoop:
    """A user defined hoop; the size is encoded in its id."""
    return Hoop(f"{_CUSTOM_PREFIX}{width:g}x{height:g}", "", width, height)


def get_hoop(hoop_id: str) -> Hoop:
    """Look up a hoop by id. Unknown ids fall back to the default hoop."""
    if hoop_id.startswith(_CUSTOM_PREFIX):
        try:
            width, height = (float(v) for v in hoop_id[len(_CUSTOM_PREFIX) :].split("x"))
        except ValueError:
            return get_hoop(DEFAULT_HOOP_ID)
        if not all(math.isfinite(v) and v > 0 for v in (width, height)):
            return get_hoop(DEFAULT_HOOP_ID)
        return custom_hoop(width, height)
    for hoop in HOOPS:
        if hoop.id == hoop_id:
            return hoop
    return next(h for h in HOOPS if h.id == DEFAULT_HOOP_ID)


def smallest_hoop(width: float, height: float) -> Hoop | None:
    """The smallest catalogued hoop that takes a centred design of this size."""
    fitting = [h for h in HOOPS if h.fits(width, height)]
    return min(fitting, key=lambda h: (h.width * h.height, h.id), default=None)


@dataclass(frozen=True)
class HoopCodeChoice:
    """The JEF hoop code to write, and whether it is backed by documentation."""

    code: int
    documented: bool


# Hoop sizes for the publicly known codes, smallest first.
KNOWN_JEF_HOOPS: tuple[tuple[int, float, float], ...] = (
    (1, 50, 50),
    (3, 126, 110),
    (2, 140, 200),
    (4, 200, 200),
)


def choose_jef_code(
    width: float,
    height: float,
    hoop: Hoop | None = None,
    learned: Mapping[str, int] | None = None,
) -> HoopCodeChoice:
    """Select the hoop code for a design of ``width`` x ``height`` millimetres.

    A code that the user taught the application for exactly this hoop wins. Next
    comes the documented code of the selected hoop, then the smallest documented
    hoop that takes the design. For larger designs no code is documented; the
    largest known one is returned and marked as undocumented.
    """
    if hoop is not None and hoop.fits(width, height):
        if learned and hoop.id in learned:
            return HoopCodeChoice(learned[hoop.id], True)
        if hoop.jef_code is not None:
            return HoopCodeChoice(hoop.jef_code, True)
    for code, max_width, max_height in KNOWN_JEF_HOOPS:
        if width <= max_width and height <= max_height:
            return HoopCodeChoice(code, True)
    return HoopCodeChoice(4, False)
