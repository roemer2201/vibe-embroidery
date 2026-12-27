"""The open design with its history, selection and stitch plan."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from vibe_embroidery.core.checks import Issue, check_plan
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import rotation
from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.ui.renderer import Scene, prepare
from vibe_embroidery.ui.worker import Worker

log = logging.getLogger(__name__)

_MAX_HISTORY = 200
_MERGE_SECONDS = 1.5


@dataclass(frozen=True, eq=False)
class _Turn:
    source: Document
    targets: frozenset[str]
    degrees: float


@dataclass(frozen=True, eq=False)
class _State:
    label: str
    document: Document
    selection: frozenset[str]
    turn: _Turn | None = None


@dataclass(frozen=True, eq=False)
class _Result:
    document: Document
    plan: StitchPlan
    scene: Scene
    issues: list[Issue]


class Session(QObject):
    """Holds everything the windows and panels show and change.

    Documents are immutable, so undo simply returns to an earlier one. The stitches are
    computed in the background; until they arrive, ``plan`` belongs to ``planned``.
    """

    document_changed = Signal()
    selection_changed = Signal()
    history_changed = Signal()
    plan_changed = Signal()
    busy_changed = Signal(bool)
    failed = Signal(str)

    def __init__(self, document: Document | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._planner = Planner()
        self._worker = Worker("planner", self)
        self._worker.finished.connect(self._plan_arrived)
        self._worker.failed.connect(self.failed)
        self._worker.busy_changed.connect(self.busy_changed)
        self.path: Path | None = None
        self.plan = StitchPlan()
        self.scene = Scene()
        self.issues: list[Issue] = []
        self.planned = Document()
        self._history = [_State("", document or Document(), frozenset())]
        self._position = 0
        self._merge = ("", 0.0)
        self._saved = self.document

    # State -------------------------------------------------------------------

    @property
    def document(self) -> Document:
        return self._history[self._position].document

    @property
    def selection(self) -> frozenset[str]:
        return self._history[self._position].selection

    @property
    def modified(self) -> bool:
        return self.document is not self._saved

    @property
    def busy(self) -> bool:
        return self._worker.busy

    def open(self, document: Document, path: Path | None = None) -> None:
        """Replace everything, including the history."""
        self._history = [_State("", document, frozenset())]
        self._position = 0
        self._merge = ("", 0.0)
        self._saved = document
        self.path = path
        self._announce()

    def mark_saved(self, path: Path) -> None:
        self.path = path
        self._saved = self.document
        self._merge = ("", 0.0)
        self.history_changed.emit()

    def stop(self) -> None:
        self._worker.stop()

    # Changes -------------------------------------------------------------------

    def change(
        self,
        label: str,
        document: Document,
        selection: Iterable[str] | None = None,
        merge: str = "",
        planner: Planner | None = None,
        *,
        turn: _Turn | None = None,
    ) -> None:
        """Make a new document current.

        Changes with the same ``merge`` key in quick succession become one undo step.
        ``planner`` may already know the stitches of new elements.
        """
        if document is self.document:
            return
        chosen = self.selection if selection is None else frozenset(selection)
        chosen &= {e.id for e in document.elements}
        state = _State(label, document, chosen, turn)
        key, moment = self._merge
        now = time.monotonic()
        del self._history[self._position + 1 :]
        if merge and merge == key and now - moment < _MERGE_SECONDS and self._position > 0:
            self._history[-1] = state
        else:
            self._history.append(state)
            del self._history[: max(0, len(self._history) - _MAX_HISTORY)]
        self._position = len(self._history) - 1
        self._merge = (merge, now)
        log.debug("change %r: %d parts, %d selected", label, len(document.elements), len(chosen))
        self._announce(planner)

    def edit(self, label: str, change: Callable[[Document], Document], merge: str = "") -> None:
        self.change(label, change(self.document), merge=merge)

    def rotate(self, label: str, ids: Iterable[str], degrees: float) -> None:
        """Turn from the original outlines, keeping a separate undo step for each click."""
        targets = frozenset(ids)
        previous = self._history[self._position].turn
        source = self.document
        if previous is not None and previous.targets == targets:
            source = previous.source
            degrees += previous.degrees
        bounds = source.bounds_of(targets)
        if bounds is None:
            return
        degrees %= 360
        if degrees == 0:
            self.change(label, source)
            return
        document = source.transform(targets, rotation(degrees, bounds.centre))
        self.change(label, document, turn=_Turn(source, targets, degrees))

    def select(self, ids: Iterable[str]) -> None:
        chosen = frozenset(ids) & {e.id for e in self.document.elements}
        if chosen != self.selection:
            self._merge = ("", 0.0)
            current = self._history[self._position]
            self._history[self._position] = replace(current, selection=chosen)
            self.selection_changed.emit()

    # History -------------------------------------------------------------------

    @property
    def undo_label(self) -> str | None:
        return self._history[self._position].label if self._position > 0 else None

    @property
    def redo_label(self) -> str | None:
        if self._position + 1 < len(self._history):
            return self._history[self._position + 1].label
        return None

    def undo(self) -> None:
        if self._position > 0:
            self._step(-1)

    def redo(self) -> None:
        if self._position + 1 < len(self._history):
            self._step(1)

    def _step(self, direction: int) -> None:
        self._position += direction
        self._merge = ("", 0.0)
        log.debug("history: state %d of %d", self._position + 1, len(self._history))
        self._announce()

    # Stitches --------------------------------------------------------------------

    def _announce(self, known: Planner | None = None) -> None:
        self.document_changed.emit()
        self.selection_changed.emit()
        self.history_changed.emit()
        document = self.document

        def job(obsolete: Callable[[], bool]) -> _Result:
            if known is not None:
                self._planner.learn(known)
            plan = self._planner.plan(document, cancelled=obsolete)
            return _Result(document, plan, prepare(plan, document), check_plan(plan, document))

        self._worker.start(job)

    def _plan_arrived(self, result: _Result) -> None:
        self.planned = result.document
        self.plan = result.plan
        self.scene = result.scene
        self.issues = result.issues
        codes = [issue.code for issue in result.issues]
        log.debug("plan: %d stitches, remarks %s", len(result.plan.flat), codes)
        self.plan_changed.emit()
