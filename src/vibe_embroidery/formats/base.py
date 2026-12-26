"""Types shared by the file formats and the bridge to the pystitch library."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from pystitch import EmbPattern
from pystitch.EmbConstant import (
    COLOR_CHANGE,
    COMMAND_MASK,
    END,
    JUMP,
    NEEDLE_SET,
    SEQUIN_EJECT,
    STITCH,
    STOP,
    TRIM,
)
from pystitch.EmbThread import EmbThread

from vibe_embroidery.core.errors import AppError
from vibe_embroidery.core.hoops import Hoop, HoopCodeChoice
from vibe_embroidery.core.stitchplan import Lead, PlanStep, StitchPlan, StitchRun
from vibe_embroidery.core.threads import Thread

# Machine files count in steps of 0.1 mm.
UNITS_PER_MM = 10.0


class FormatError(AppError):
    """The file is damaged, not supported or could not be verified after writing."""


@dataclass(frozen=True)
class FileInfo:
    """Header facts worth showing to the user."""

    format: str
    name: str = ""
    has_colours: bool = True
    hoop_code: int | None = None
    fields: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, eq=False)
class DesignFile:
    """The content of an embroidery file."""

    plan: StitchPlan
    info: FileInfo


@dataclass(frozen=True)
class WriteOptions:
    """Choices for writing a machine file."""

    name: str = ""
    trims: bool = True  # write explicit thread cutting commands
    centre: bool = True  # put the middle of the design into the middle of the hoop
    hoop: Hoop | None = None
    learned_hoop_codes: Mapping[str, int] = field(default_factory=dict)
    hoop_code: int | None = None  # force a specific JEF hoop code


@dataclass(frozen=True)
class WriteReport:
    """What was written, for messages and logs."""

    format: str
    size: int
    stitches: int
    hoop: HoopCodeChoice | None = None


def ascii_name(name: str, limit: int) -> str:
    """Reduce a name to the characters that every machine can display."""
    replacements = {
        "\u00e4": "ae", "\u00f6": "oe", "\u00fc": "ue", "\u00df": "ss",
        "\u00c4": "Ae", "\u00d6": "Oe", "\u00dc": "Ue",
    }  # fmt: skip
    text = "".join(replacements.get(c, c) for c in name)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9 _.+-]", "_", text).strip()
    return text[:limit].strip()


def to_units(points: np.ndarray) -> np.ndarray:
    """Positions in whole machine units.

    After a quarter turn, all stitches of a design may lie exactly between two units. Then
    all have to go the same way, otherwise the distances between them change. The tiny
    summand makes up for decimal fractions that a computer cannot store exactly.
    """
    return np.floor(points * UNITS_PER_MM + 0.5 + 1e-6).astype(int)


def plan_to_pattern(plan: StitchPlan, options: WriteOptions) -> EmbPattern:
    """Convert a plan to a pystitch pattern in machine units."""
    pattern = EmbPattern()
    offset = np.zeros(2)
    if options.centre and len(plan):
        # Shift by whole machine units: every stitch then keeps its exact shape.
        offset = np.round(np.array(plan.bounds.centre) * UNITS_PER_MM) / UNITS_PER_MM
    previous: Thread | None = None
    for step in plan:
        if previous is None:
            pattern.add_thread(_to_emb_thread(step.thread))
        elif not previous.same_colour(step.thread):
            pattern.add_thread(_to_emb_thread(step.thread))
            if options.trims:
                pattern.add_command(TRIM)
            pattern.add_command(COLOR_CHANGE)
        else:
            if step.run.lead is Lead.TRIM and options.trims:
                pattern.add_command(TRIM)
            # Editing an imported block can leave a pause on the first run or on a
            # thread change. Only a pause between runs of the same colour needs STOP.
            if step.run.stop:
                pattern.add_command(STOP)
        points = to_units(step.run.points - offset)
        if previous is not None and step.run.lead is not Lead.SEW:
            pattern.add_stitch_absolute(JUMP, int(points[0][0]), int(points[0][1]))
        for x, y in points.tolist():
            pattern.add_stitch_absolute(STITCH, x, y)
        previous = step.thread
    pattern.add_command(END)
    return pattern


def pattern_to_plan(pattern: EmbPattern, threads: Sequence[Thread]) -> StitchPlan:
    """Convert a pystitch pattern to a plan, one step per uninterrupted run."""
    steps: list[PlanStep] = []
    points: list[tuple[float, float]] = []
    lead, stop, colour = Lead.TRIM, False, 0

    def finish() -> None:
        nonlocal lead, stop
        if points:
            thread = threads[colour]
            run = StitchRun(np.array(points) / UNITS_PER_MM, lead, stop)
            steps.append(PlanStep(thread, run))
            points.clear()
            lead, stop = Lead.JUMP, False

    for x, y, raw in pattern.stitches:
        command = raw & COMMAND_MASK
        if command in (STITCH, SEQUIN_EJECT):
            points.append((x, y))
        elif command == JUMP:
            finish()
        elif command == TRIM:
            finish()
            lead = Lead.TRIM
        elif command in (COLOR_CHANGE, NEEDLE_SET):
            finish()
            # A change before the first stitch does not use up a colour.
            if steps:
                colour = min(colour + 1, len(threads) - 1)
                # Some files repeat the current thread to pause the machine.
                if steps[-1].thread.same_colour(threads[colour]):
                    stop = True
            lead = Lead.TRIM
        elif command == STOP:
            finish()
            stop = True
        elif command == END:
            break
    finish()
    return StitchPlan.from_steps(steps)


def _to_emb_thread(thread: Thread) -> EmbThread:
    result = EmbThread()
    result.set_color(*thread.rgb)
    result.description = thread.name or None
    result.catalog_number = thread.code or None
    result.brand = thread.brand or None
    return result


def verify_written(plan: StitchPlan, reread: StitchPlan, options: WriteOptions) -> None:
    """Compare what the machine will read with what was meant to be written."""
    expected, actual = plan.flat, reread.flat
    if len(expected) != len(actual):
        raise FormatError(
            "verification failed: {written} stitches written, {found} read back",
            written=len(expected),
            found=len(actual),
        )
    if len(expected) == 0:
        return
    offset = np.zeros(2)
    if options.centre:
        offset = np.round(np.array(plan.bounds.centre) * UNITS_PER_MM) / UNITS_PER_MM
    if not np.array_equal(to_units(expected.xy - offset), to_units(actual.xy)):
        raise FormatError("verification failed: stitch positions differ after reading back")
    # DST encodes stops as colour changes. Both must occur at the intended stitch.
    if not np.array_equal(expected.block, actual.block):
        raise FormatError("verification failed: colour changes or stops differ after reading back")
