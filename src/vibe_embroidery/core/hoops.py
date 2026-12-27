"""Embroidery hoops with their JEF hoop codes.

JEF files name the intended hoop by a number. Janome never published the list. The
codes 0 to 4 are known from reverse engineering, 15 and 41 from files whose hoop is
stated by the provider, see docs/PLANUNG.md. Hoops without a known code have
``jef_code = None``; the user can teach the application the missing codes from existing
files (see core/config.py).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

# Files count in steps of 0.1 mm, so an odd number of steps cannot be centred exactly and
# needs one step more. An own hoop of 182.9 mm still takes a design of 182.9 mm. For hoops of
# whole millimetres this changes nothing, the next larger design needs 0.2 mm more.
_TOLERANCE = 0.15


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

    def fits(self, width: float, height: float) -> bool:
        """Whether the hoop provides this field, see Bounds.required_field()."""
        return width <= self.width + _TOLERANCE and height <= self.height + _TOLERANCE


HOOPS: tuple[Hoop, ...] = (
    # Memory Craft 550E, supplied and optional hoops
    Hoop("SQ14b", "SQ14b", 140, 140, jef_code=15),
    Hoop("RE20b", "RE20b", 140, 200, jef_code=2),
    Hoop("SQ20b", "SQ20b", 200, 200, jef_code=4),
    Hoop("RE28b", "RE28b", 200, 280, jef_code=41),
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
    """The JEF hoop code to write, and whether it is known to be right."""

    code: int
    documented: bool


# Codes for hoops without a code of their own, smallest first. Code 15 is left out: it
# is known from files for newer machines only.
KNOWN_JEF_HOOPS: tuple[tuple[int, float, float], ...] = (
    (1, 50, 50),
    (3, 126, 110),
    (2, 140, 200),
    (4, 200, 200),
    (41, 200, 280),
)
# JPX files that a partner of Janome offers for the RE36b contain this instead of a code.
JEF_PLACEHOLDER = 0xFFFF
# Code 4 has two published sizes. The wider one in [F1] is not an MC 550E hoop.
SQ20B = get_hoop("SQ20b")
WIDE_CODE_4 = custom_hoop(230, 200)


def hoop_for_jef_code(
    code: int, learned: Mapping[str, int], width: float = 0, height: float = 0
) -> Hoop | None:
    """Resolve a file's code using the field required at the saved position.

    A learned code 4 may explain a larger design. Keep the published limit if none
    of the learned hoops fits, so an unrelated large hoop cannot mask an error.
    """
    if code == JEF_PLACEHOLDER:
        return None
    matches = [h for h in HOOPS if h.jef_code == code]
    for hoop_id, value in learned.items():
        if value == code and (hoop := get_hoop(hoop_id)).id == hoop_id:
            matches.append(hoop)
    if code == SQ20B.jef_code:
        standard = WIDE_CODE_4 if width > SQ20B.width else SQ20B
        if standard.fits(width, height):
            return standard
        return next((h for h in matches if h.fits(width, height)), standard)
    # B and RE20b share a code but have the same dimensions.
    if len({(h.width, h.height) for h in matches}) != 1:
        return None
    return matches[0]


def choose_jef_code(
    width: float,
    height: float,
    hoop: Hoop | None = None,
    learned: Mapping[str, int] | None = None,
) -> HoopCodeChoice:
    """Select the hoop code for a design of ``width`` x ``height`` millimetres.

    A code that the user taught the application for exactly this hoop wins. Next
    comes the known code of the selected hoop, then the smallest hoop with a known
    code that takes the design. For larger designs no code is known. The result then
    is a mere attempt and marked as undocumented.
    """
    if hoop is not None and hoop.fits(width, height):
        if learned and hoop.id in learned and learned[hoop.id] != JEF_PLACEHOLDER:
            return HoopCodeChoice(learned[hoop.id], True)
        if hoop.jef_code is not None:
            return HoopCodeChoice(hoop.jef_code, True)
    for code, max_width, max_height in KNOWN_JEF_HOOPS:
        if width <= max_width and height <= max_height:
            return HoopCodeChoice(code, True)
    return HoopCodeChoice(4 if WIDE_CODE_4.fits(width, height) else JEF_PLACEHOLDER, False)
