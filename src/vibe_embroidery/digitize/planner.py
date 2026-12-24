"""Compile a document into a stitch plan, reusing results for unchanged elements."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import Element, ShapeElement, StitchElement, StitchType
from vibe_embroidery.core.fabrics import Fabric
from vibe_embroidery.core.stitchplan import Lead, PlanStep, Role, StitchPlan, StitchRun
from vibe_embroidery.core.threads import Thread, janome_chart
from vibe_embroidery.digitize.applique import Above, hidden_by_border
from vibe_embroidery.digitize.generate import XY, Section, distance, generate, nearest_point
from vibe_embroidery.digitize.ties import tie_in, tie_off

# Gaps up to this size are crossed with an ordinary stitch, mm.
_SEW_GAP = 0.8
# Beyond this distance the thread is cut, mm.
_TRIM_GAP = 2.0

# Stitch types that hide what lies underneath.
_DENSE = (StitchType.FILL, StitchType.SATIN, StitchType.FILL_SATIN)

# Threads for placement and tack-down lines. They only have to differ from their
# neighbours, so that the machine stops; blue and red are easy to tell apart.
_MARKER_CODES = ("207", "225", "226", "204")


class Cancelled(Exception):
    """The caller no longer needs the result."""


@dataclass
class _Entry:
    element: ShapeElement
    fabric: Fabric
    start: XY | None
    end: XY | None
    above: tuple[ShapeElement, ...]  # later elements that cover edges of this one
    sections: tuple[Section, ...]


class Planner:
    """Computes plans. Keep one instance per document to profit from its cache."""

    def __init__(self) -> None:
        self._cache: dict[str, _Entry] = {}

    def plan(
        self,
        document: Document,
        progress: Callable[[int, int], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> StitchPlan:
        """Digitize all visible elements in their order."""
        elements = [e for e in document.elements if e.visible]
        builder = _Builder()
        used: set[str] = set()
        for index, element in enumerate(elements):
            if cancelled is not None and cancelled():
                raise Cancelled
            if isinstance(element, StitchElement):
                builder.add_stitches(element)
            else:
                used.add(element.id)
                builder.add_sections(element, self._sections(elements, index, document.fabric))
            if progress is not None:
                progress(index + 1, len(elements))
        for element_id in set(self._cache) - used:
            del self._cache[element_id]
        return builder.finish()

    def learn(self, other: Planner) -> None:
        """Take over results, e.g. from a preview whose elements are now used."""
        self._cache.update(other._cache)

    def _sections(self, elements: list[Element], index: int, fabric: Fabric) -> tuple[Section, ...]:
        element = elements[index]
        assert isinstance(element, ShapeElement)
        start = _hint(element, elements[index - 1]) if index > 0 else None
        end = _hint(element, elements[index + 1]) if index + 1 < len(elements) else None
        above: list[ShapeElement] = []
        if element.is_applique:
            above = [
                e for e in elements[index + 1 :]
                if isinstance(e, ShapeElement) and e.is_area
                and (e.is_applique or e.settings.stitch_type in _DENSE)
                and e.geometry.intersects(element.geometry)
            ]  # fmt: skip
        entry = self._cache.get(element.id)
        sections = None
        if entry is not None and entry.fabric == fabric:
            sections = _reuse(entry, element, start, end, above)
        if sections is None:
            covering = None
            if above:
                covering = Above(
                    shapely.union_all([e.geometry for e in above if e.is_applique]),
                    shapely.union_all([e.geometry for e in above if not e.is_applique]),
                    shapely.union_all(
                        [hidden_by_border(e.geometry, e.settings) for e in above if e.is_applique]
                    ),
                )
            sections = generate(element, fabric, start, end, covering)
        self._cache[element.id] = _Entry(element, fabric, start, end, tuple(above), sections)
        return sections


def _reuse(
    entry: _Entry,
    element: ShapeElement,
    start: XY | None,
    end: XY | None,
    above: list[ShapeElement],
) -> tuple[Section, ...] | None:
    """The known stitches, if everything they depend on is the same or moved together."""
    shift = _shift(entry.element, element)
    if shift is None or len(above) != len(entry.above):
        return None
    dx, dy = shift
    for old, new in zip(entry.above, above, strict=True):
        other = _shift(old, new)
        if other is None or max(abs(other[0] - dx), abs(other[1] - dy)) > 1e-6:
            return None
    for before, after in ((entry.start, start), (entry.end, end)):
        if before is None or after is None:
            if before is not after:
                return None
        # Hints are rounded to 0.01 mm.
        elif max(abs(before[0] + dx - after[0]), abs(before[1] + dy - after[1])) > 0.011:
            return None
    if dx == dy == 0.0:
        return entry.sections
    offset = np.array([dx, dy])
    return tuple(replace(s, runs=tuple(p + offset for p in s.runs)) for s in entry.sections)


def _shift(old: ShapeElement, new: ShapeElement) -> tuple[float, float] | None:
    """How far a shape was moved, or None if anything else has changed."""
    if old.settings != new.settings:
        return None
    if old.geometry is new.geometry:
        return 0.0, 0.0
    before, after = shapely.get_coordinates(old.geometry), shapely.get_coordinates(new.geometry)
    if old.geometry.geom_type != new.geometry.geom_type or before.shape != after.shape:
        return None
    if len(before) == 0:
        return 0.0, 0.0
    delta = after - before
    if np.abs(delta - delta[0]).max() > 1e-6:
        return None
    return float(delta[0][0]), float(delta[0][1])


def _hint(element: ShapeElement, neighbour: Element) -> XY | None:
    """Where the thread comes from or continues to, if it stays the same."""
    if not isinstance(neighbour, ShapeElement) or element.is_applique or neighbour.is_applique:
        return None
    if not element.thread.same_colour(neighbour.thread):
        return None
    if element.geometry.is_empty or neighbour.geometry.is_empty:
        return None
    x, y = nearest_point(element.geometry, neighbour.geometry)
    return round(x, 2), round(y, 2)


class _Builder:
    """Collects steps and decides how the machine gets from one run to the next."""

    def __init__(self) -> None:
        self._steps: list[PlanStep] = []
        self._own: list[bool] = []  # True for generated runs, which get tie stitches

    def add_stitches(self, element: StitchElement) -> None:
        for run in element.runs:
            self._steps.append(PlanStep(element.thread, run, element.id))
            self._own.append(False)

    def add_sections(self, element: ShapeElement, sections: tuple[Section, ...]) -> None:
        for section in sections:
            thread, role = element.thread, section.role
            if role is Role.TACKDOWN and not element.settings.trim_in_place:
                role = Role.COVER  # the fabric is cut already, so there is no need to stop
            if role in (Role.PLACEMENT, Role.TACKDOWN):
                previous = self._steps[-1].thread if self._steps else None
                thread = _marker(previous, element.thread)
            for number, points in enumerate(section.runs):
                lead = Lead.TRIM
                if self._steps:
                    last = self._steps[-1]
                    joined = last.thread.same_colour(thread) and last.role is role
                    same = number > 0 or last.element_id == element.id
                    if joined and (same or last.role is Role.NORMAL):
                        lead = _lead(distance(last.run.points[-1], points[0]))
                step = PlanStep(thread, StitchRun(points, lead), element.id, role)
                self._steps.append(step)
                self._own.append(True)

    def finish(self) -> StitchPlan:
        """Add tie stitches wherever the thread begins or ends."""
        steps = []
        for index, step in enumerate(self._steps):
            if not self._own[index]:
                steps.append(step)
                continue
            points = step.run.points
            following = self._steps[index + 1] if index + 1 < len(self._steps) else None
            begins = index == 0 or step.run.lead is not Lead.SEW
            ends = (
                following is None
                or following.run.lead is not Lead.SEW
                or not following.thread.same_colour(step.thread)
            )
            if begins:
                points = tie_in(points)
            if ends:
                points = tie_off(points)
            run = StitchRun(points, step.run.lead, step.run.stop)
            steps.append(PlanStep(step.thread, run, step.element_id, step.role))
        return StitchPlan.from_steps(steps)


def _lead(gap: float) -> Lead:
    if gap <= _SEW_GAP:
        return Lead.SEW
    return Lead.JUMP if gap <= _TRIM_GAP else Lead.TRIM


def _marker(previous: Thread | None, cover: Thread) -> Thread:
    """A thread for an auxiliary line that differs from its neighbours."""
    by_code = {t.code: t for t in janome_chart()}
    for code in _MARKER_CODES:
        candidate = by_code[code]
        if candidate.same_colour(cover) or (previous and candidate.same_colour(previous)):
            continue
        return candidate
    raise AssertionError("two neighbours cannot exclude four markers")
