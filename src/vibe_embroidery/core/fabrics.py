"""Fabric presets: starting values for density, pull compensation and underlay."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Fabric:
    """Default stitch parameters for a kind of fabric.

    ``pull_compensation`` is added on each side of a shape. The values for cotton,
    t-shirt and fleece follow the Wilcom documentation; everything else is a
    starting value that needs a test stitch-out (see docs/PLANUNG.md).
    """

    id: str
    name: str
    row_spacing: float  # distance between neighbouring fill rows, mm
    satin_spacing: float  # distance between two peaks on the same side, mm
    pull_compensation: float  # per side, mm
    fill_length: float = 4.0  # stitch length inside fills, mm
    underlay: int = 2  # 0 = none, 1 = light, 2 = normal, 3 = heavy


FABRICS: tuple[Fabric, ...] = (
    Fabric("cotton", "Cotton, woven fabric", 0.25, 0.40, 0.20),
    Fabric("tshirt", "T-shirt, jersey", 0.25, 0.40, 0.35, underlay=3),
    Fabric("fleece", "Fleece, sweatshirt", 0.25, 0.40, 0.40, underlay=3),
    Fabric("towel", "Terry towel", 0.24, 0.38, 0.40, underlay=3),
    Fabric("denim", "Denim, canvas", 0.27, 0.42, 0.20),
    Fabric("light", "Thin fabric, batiste, silk", 0.30, 0.45, 0.20, underlay=1),
    Fabric("felt", "Felt, leather", 0.30, 0.48, 0.15, fill_length=4.5, underlay=1),
)

DEFAULT_FABRIC_ID = "cotton"


def get_fabric(fabric_id: str) -> Fabric:
    """Look up a fabric preset. Unknown ids fall back to the default preset."""
    for fabric in FABRICS:
        if fabric.id == fabric_id:
            return fabric
    return next(f for f in FABRICS if f.id == DEFAULT_FABRIC_ID)
