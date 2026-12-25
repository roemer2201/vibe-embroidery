"""Design elements: shapes with stitch settings, or ready-made stitches.

Elements are immutable. Editing means replacing an element by a changed copy, which
keeps undo simple and lets unchanged elements reuse their computed stitches.
"""

from __future__ import annotations

import enum
import math
import uuid
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.stitchplan import Bounds, StitchRun, concat_points
from vibe_embroidery.core.threads import Thread

IDENTITY = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class StitchType(enum.Enum):
    """How a shape is turned into stitches."""

    FILL = "fill"  # rows of stitches (tatami)
    SATIN = "satin"  # columns following the shape
    FILL_SATIN = "fill_satin"  # rows with a satin border on top
    BORDER = "border"  # satin line along the outline only
    RUN = "run"  # running stitch along the line or outline
    APPLIQUE = "applique"  # a piece of fabric, sewn on along its edge


class CoverStitch(enum.Enum):
    """How the raw edge of an applique is covered."""

    SATIN = "satin"
    ZIGZAG = "zigzag"
    BLANKET = "blanket"
    RUN = "run"  # triple stitch only, the edge stays visible


@dataclass(frozen=True)
class StitchSettings:
    """Stitch parameters of a shape. ``None`` means "use the fabric preset"."""

    stitch_type: StitchType = StitchType.FILL
    # Rows
    row_spacing: float | None = None
    fill_length: float | None = None
    # Degrees counter-clockwise from horizontal as seen on screen, None = automatic
    fill_angle: float | None = None
    # Satin
    satin_spacing: float | None = None
    min_width: float = 1.0  # thinner columns are widened to stay sewable
    max_width: float = 7.0  # longer satin stitches are split
    line_width: float = 2.0  # width of satin lines and borders
    # Running stitch
    run_length: float = 2.5
    run_passes: int = 1  # 1 = single, 2 = there and back, 3 = triple stitch
    # Applique
    cover: CoverStitch = CoverStitch.SATIN
    cover_width: float = 3.5
    trim_in_place: bool = True  # stop after the tack-down so that the fabric can be cut
    # Common
    pull_compensation: float | None = None
    underlay: int | None = None  # 0 = none .. 3 = heavy


def valid_outline(geometry: BaseGeometry) -> BaseGeometry:
    """Repair an area whose edges cross by a hair.

    Pictures consist of areas that touch each other. Rounding the corners, which every
    rotation does, can make such edges cross, and then no stitches can be calculated.
    """
    if geometry.geom_type not in ("Polygon", "MultiPolygon") or geometry.is_valid:
        return geometry
    # The default method returns a mixture of areas and lines, which is no area any more.
    return shapely.make_valid(geometry, method="structure", keep_collapsed=False)


@dataclass(frozen=True, eq=False)
class ShapeElement:
    """An area or a set of lines that is digitized with the given settings."""

    geometry: BaseGeometry
    thread: Thread
    settings: StitchSettings = field(default_factory=StitchSettings)
    name: str = ""
    id: str = field(default_factory=new_id)
    group: str = ""
    visible: bool = True
    patch: str = "#d9c7a8"  # colour of the fabric piece, only used by appliques

    @property
    def is_applique(self) -> bool:
        return (
            self.settings.stitch_type is StitchType.APPLIQUE
            and self.is_area
            and not self.geometry.is_empty
        )

    @property
    def is_area(self) -> bool:
        return self.geometry.geom_type in ("Polygon", "MultiPolygon")

    @property
    def bounds(self) -> Bounds:
        if self.geometry.is_empty:
            return Bounds(0.0, 0.0, 0.0, 0.0)
        return Bounds(*(float(v) for v in self.geometry.bounds))

    def transformed(self, matrix: np.ndarray) -> ShapeElement:
        """Apply a 2x3 affine matrix. Stitch density stays the same."""
        (a, b, tx), (c, d, ty) = matrix.tolist()
        geometry = valid_outline(affinity.affine_transform(self.geometry, [a, b, c, d, tx, ty]))
        settings = self.settings
        if settings.fill_angle is not None:
            angle = math.radians(settings.fill_angle)
            x, y = math.cos(angle), -math.sin(angle)  # y points down
            turned = math.degrees(math.atan2(-(c * x + d * y), a * x + b * y)) % 180.0
            settings = replace(settings, fill_angle=round(turned, 3) % 180.0)
        return replace(self, geometry=geometry, settings=settings)


@dataclass(frozen=True, eq=False)
class StitchElement:
    """Stitches from an embroidery file, sewn exactly as they are."""

    runs: tuple[StitchRun, ...]
    thread: Thread
    name: str = ""
    id: str = field(default_factory=new_id)
    group: str = ""
    visible: bool = True

    @property
    def bounds(self) -> Bounds:
        return Bounds.of(concat_points([r.points for r in self.runs]))

    def transformed(self, matrix: np.ndarray) -> StitchElement:
        return replace(self, runs=tuple(r.transformed(matrix) for r in self.runs))


Element = ShapeElement | StitchElement


def translation(dx: float, dy: float) -> np.ndarray:
    return np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]])


def compose(outer: np.ndarray, inner: np.ndarray) -> np.ndarray:
    """The matrix that applies ``inner`` first and ``outer`` second."""
    linear = outer[:, :2] @ inner[:, :2]
    offset = outer[:, :2] @ inner[:, 2] + outer[:, 2]
    return np.column_stack([linear, offset])


def about(centre: tuple[float, float], linear: np.ndarray) -> np.ndarray:
    """A linear transformation that keeps ``centre`` in place."""
    c = np.array(centre)
    return np.column_stack([linear, c - linear @ c])


def rotation(degrees: float, centre: tuple[float, float] = (0.0, 0.0)) -> np.ndarray:
    """Rotation, clockwise on screen for positive angles."""
    r = math.radians(degrees)
    linear = np.array([[math.cos(r), -math.sin(r)], [math.sin(r), math.cos(r)]])
    # At right angles the axes swap exactly. Even tiny residues can change satin paths.
    return about(centre, np.rint(linear) if degrees % 90 == 0 else linear)


def scaling(sx: float, sy: float, centre: tuple[float, float] = (0.0, 0.0)) -> np.ndarray:
    """Scaling; negative factors mirror."""
    return about(centre, np.diag([sx, sy]))
