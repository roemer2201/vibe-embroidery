"""Stitch plans: the result of digitizing, ready to be shown, checked and exported.

Coordinates are millimetres with the origin in the middle of the hoop, x to the
right and y down. A plan is a sequence of runs. Within a run the thread is never
interrupted; the ``lead`` of a run says how the machine gets to its first point.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np

from vibe_embroidery.core.threads import Thread

# Both machine formats count in steps of 0.1 mm.
UNITS_PER_MM = 10.0


def to_units(points: np.ndarray) -> np.ndarray:
    """Round half units in the same direction, even after turning a whole design.

    The small allowance covers decimal fractions that cannot be stored exactly.
    """
    return np.floor(points * UNITS_PER_MM + 0.5 + 1e-6).astype(int)


class Lead(enum.Enum):
    """How the needle travels from the previous run to the start of a run."""

    SEW = "sew"  # an ordinary connecting stitch
    JUMP = "jump"  # move without sewing, the thread stays connected
    TRIM = "trim"  # cut the thread, then move


@dataclass(frozen=True, eq=False)
class StitchRun:
    """Needle penetrations sewn without interruption."""

    points: np.ndarray
    lead: Lead = Lead.TRIM
    stop: bool = False  # machine stops before this run (e.g. for applique)

    def __post_init__(self) -> None:
        points = np.asarray(self.points, dtype=np.float64).reshape(-1, 2)
        points.setflags(write=False)
        object.__setattr__(self, "points", points)

    def __len__(self) -> int:
        return len(self.points)

    def with_lead(self, lead: Lead) -> StitchRun:
        return replace(self, lead=lead)

    def transformed(self, matrix: np.ndarray) -> StitchRun:
        """Apply a 2x3 affine matrix to all points."""
        return replace(self, points=self.points @ matrix[:, :2].T + matrix[:, 2])


class Role(enum.Enum):
    """The purpose of a step. Appliques need the user to act after some of them."""

    NORMAL = "normal"
    PLACEMENT = "placement"  # afterwards: lay the fabric on the marked place
    TACKDOWN = "tackdown"  # afterwards: cut off the excess fabric
    COVER = "cover"  # covers the edge of the fabric


@dataclass(frozen=True, eq=False)
class PlanStep:
    """One run together with its thread and the element it belongs to."""

    thread: Thread
    run: StitchRun
    element_id: str = ""
    role: Role = Role.NORMAL


# Values of FlatPlan.kind: how the needle arrived at a penetration.
KIND_STITCH = 0
KIND_JUMP = 1
KIND_TRIM = 2
KIND_COLOUR = 3


@dataclass(frozen=True, eq=False)
class FlatPlan:
    """All needle penetrations of a plan in flat arrays (for drawing and analysis)."""

    xy: np.ndarray  # (n, 2) millimetres
    kind: np.ndarray  # (n,) one of the KIND_ constants
    block: np.ndarray  # (n,) index into StitchPlan.colour_blocks
    step: np.ndarray  # (n,) index into StitchPlan.steps

    def __len__(self) -> int:
        return len(self.xy)

    @cached_property
    def lengths(self) -> np.ndarray:
        """Length of the stitch that ends at each point, 0 after jumps and trims."""
        if len(self.xy) == 0:
            return np.zeros(0)
        delta = np.diff(self.xy, axis=0, prepend=self.xy[:1])
        length = np.hypot(delta[:, 0], delta[:, 1])
        length[self.kind != KIND_STITCH] = 0.0
        return length


@dataclass(frozen=True)
class ColourBlock:
    """Consecutive steps sewn with the same thread without a machine stop."""

    thread: Thread
    first_step: int
    last_step: int  # inclusive
    stitches: int
    role: Role = Role.NORMAL


@dataclass(frozen=True)
class Bounds:
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y

    @property
    def centre(self) -> tuple[float, float]:
        return (self.min_x + self.max_x) / 2.0, (self.min_y + self.max_y) / 2.0

    def limits_in_units(self) -> np.ndarray:
        """The two extreme corners after rounding the individual stitches."""
        return to_units(np.array([[self.min_x, self.min_y], [self.max_x, self.max_y]]))

    def size_in_file(self) -> tuple[float, float]:
        """Width and height in mm after rounding the individual stitches."""
        low, high = self.limits_in_units()
        width, height = (high - low) / UNITS_PER_MM
        return float(width), float(height)

    def offset_in_units(self, centre: bool) -> np.ndarray:
        """Move the rounded stitches together, with an odd unit on the positive side."""
        if not centre:
            return np.zeros(2, dtype=int)
        low, high = self.limits_in_units()
        return (low + high) // 2

    def required_field(self, centre: bool) -> tuple[float, float]:
        """Hoop size in mm needed by the stitches at their actual machine positions."""
        low, high = self.limits_in_units() - self.offset_in_units(centre)
        width, height = 2 * np.maximum(-low, high) / UNITS_PER_MM
        return float(width), float(height)

    @staticmethod
    def of(points: np.ndarray) -> Bounds:
        if len(points) == 0:
            return Bounds(0.0, 0.0, 0.0, 0.0)
        low, high = points.min(axis=0), points.max(axis=0)
        return Bounds(float(low[0]), float(low[1]), float(high[0]), float(high[1]))


@dataclass(frozen=True)
class PlanStats:
    """Key figures of a plan."""

    stitches: int
    colour_changes: int
    trims: int
    jumps: int
    bounds: Bounds
    thread_length_m: float
    minutes: float


# Assumptions for the time estimate; the real values depend on machine and user.
_STITCHES_PER_MINUTE = 600.0
_SECONDS_PER_TRIM = 6.0
_SECONDS_PER_COLOUR_CHANGE = 60.0


@dataclass(frozen=True, eq=False)
class StitchPlan:
    """An ordered sequence of runs with their threads."""

    steps: tuple[PlanStep, ...] = field(default_factory=tuple)

    @staticmethod
    def from_steps(steps: Iterable[PlanStep]) -> StitchPlan:
        return StitchPlan(tuple(s for s in steps if len(s.run) > 0))

    def __len__(self) -> int:
        return len(self.steps)

    def __iter__(self) -> Iterator[PlanStep]:
        return iter(self.steps)

    @cached_property
    def colour_blocks(self) -> tuple[ColourBlock, ...]:
        blocks: list[ColourBlock] = []
        for index, step in enumerate(self.steps):
            if blocks and not step.run.stop and blocks[-1].thread.same_colour(step.thread):
                last = blocks[-1]
                blocks[-1] = replace(last, last_step=index, stitches=last.stitches + len(step.run))
            else:
                blocks.append(ColourBlock(step.thread, index, index, len(step.run), step.role))
        return tuple(blocks)

    @cached_property
    def flat(self) -> FlatPlan:
        if not self.steps:
            empty = np.zeros(0, dtype=np.int32)
            return FlatPlan(np.zeros((0, 2)), empty.astype(np.uint8), empty, empty)
        sizes = np.array([len(s.run) for s in self.steps])
        starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
        kind = np.zeros(int(sizes.sum()), dtype=np.uint8)
        lead_kind = {Lead.SEW: KIND_STITCH, Lead.JUMP: KIND_JUMP, Lead.TRIM: KIND_TRIM}
        step_block = np.zeros(len(self.steps), dtype=np.int32)
        for number, block in enumerate(self.colour_blocks):
            step_block[block.first_step : block.last_step + 1] = number
        for index, step in enumerate(self.steps):
            if index == 0:
                kind[starts[index]] = KIND_JUMP
            elif step_block[index] != step_block[index - 1]:
                kind[starts[index]] = KIND_COLOUR
            else:
                kind[starts[index]] = lead_kind[step.run.lead]
        step_index = np.repeat(np.arange(len(self.steps), dtype=np.int32), sizes)
        return FlatPlan(
            xy=np.concatenate([s.run.points for s in self.steps]),
            kind=kind,
            block=step_block[step_index],
            step=step_index,
        )

    @cached_property
    def bounds(self) -> Bounds:
        return Bounds.of(self.flat.xy)

    @cached_property
    def stats(self) -> PlanStats:
        flat = self.flat
        stitches = len(flat)
        changes = max(0, len(self.colour_blocks) - 1)
        trims = int(np.count_nonzero(flat.kind == KIND_TRIM))
        jumps = int(np.count_nonzero(flat.kind == KIND_JUMP))
        seconds = (
            stitches / _STITCHES_PER_MINUTE * 60.0
            + trims * _SECONDS_PER_TRIM
            + changes * _SECONDS_PER_COLOUR_CHANGE
        )
        return PlanStats(
            stitches=stitches,
            colour_changes=changes,
            trims=trims,
            jumps=jumps,
            bounds=self.bounds,
            thread_length_m=float(flat.lengths.sum()) / 1000.0,
            minutes=seconds / 60.0,
        )

    def transformed(self, matrix: np.ndarray) -> StitchPlan:
        return StitchPlan(tuple(replace(s, run=s.run.transformed(matrix)) for s in self.steps))

    def moved(self, dx: float, dy: float) -> StitchPlan:
        return self.transformed(np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]]))


def concat_points(parts: Sequence[np.ndarray]) -> np.ndarray:
    """Join point arrays, tolerating empty input."""
    usable = [np.asarray(p, dtype=np.float64).reshape(-1, 2) for p in parts if len(p)]
    return np.concatenate(usable) if usable else np.zeros((0, 2))
