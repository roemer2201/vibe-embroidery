"""Heavy work in the background. Only the latest request matters."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal

from vibe_embroidery.core.errors import AppError
from vibe_embroidery.digitize.planner import Cancelled
from vibe_embroidery.ui.i18n import error_text

log = logging.getLogger(__name__)

Job = Callable[[Callable[[], bool]], Any]

_LONG = 0.3  # seconds, shorter jobs would only fill the log


class Worker(QObject):
    """Runs one job at a time. Starting a job makes all earlier ones obsolete.

    A job is a function that receives another function, which tells whether the job has
    become obsolete. Results arrive in the thread that created the worker.
    """

    finished = Signal(object)
    failed = Signal(str)  # a message for the user
    busy_changed = Signal(bool)
    _done = Signal(int, object, object)

    def __init__(self, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._token = 0
        self._busy = False
        self._stopped = False
        self._done.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self, job: Job) -> None:
        if self._stopped:
            return
        self._token += 1
        self._executor.submit(self._run, self._token, job)
        self._set_busy(True)

    def cancel(self) -> None:
        """Forget the current job."""
        self._token += 1
        self._set_busy(False)

    def stop(self) -> None:
        """Cancel everything and wait for the thread to end."""
        self._stopped = True
        self.cancel()
        self._executor.shutdown(wait=True, cancel_futures=True)

    def _run(self, token: int, job: Job) -> None:
        def obsolete() -> bool:
            return token != self._token

        if obsolete():
            return
        result: object = None
        error: Exception | None = None
        started = time.perf_counter()
        try:
            result = job(obsolete)
        except Cancelled:
            return
        except AppError as problem:  # wrong input, not a fault of the program
            # The values may contain what the user typed, for example in a monogram.
            log.info("%s refused: %s", self._name, problem.template)
            error = problem
        except Exception as problem:
            log.exception("%s failed", self._name)
            error = problem
        if (seconds := time.perf_counter() - started) > _LONG:
            log.debug("%s took %.1f s", self._name, seconds)
        if not obsolete():
            self._done.emit(token, result, error)

    def _deliver(self, token: int, result: object, error: object) -> None:
        if token != self._token:
            return
        self._set_busy(False)
        if error is not None:
            assert isinstance(error, BaseException)
            self.failed.emit(error_text(error))
        else:
            self.finished.emit(result)

    def _set_busy(self, busy: bool) -> None:
        if busy != self._busy:
            self._busy = busy
            self.busy_changed.emit(busy)
