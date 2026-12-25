"""The log: what the application did and what went wrong, for finding faults later.

Every start writes a file of its own. Two open windows then do not get in each other's
way, and the log of a start that crashed is still there afterwards. The files stay on the
computer of the user; they contain names and folders of files, but no texts of monograms.
"""

from __future__ import annotations

import contextlib
import faulthandler
import logging
import os
import sys
import threading
import time
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

from vibe_embroidery.core.config import config_dir

_KEPT = 10  # starts
_MOST_BYTES = 2_000_000  # per file; one older part of the same start is kept as well
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"

log = logging.getLogger(__name__)


class _LogFile(RotatingFileHandler):
    """A log file that also receives the last words of a crash in native code."""

    def _open(self) -> TextIOWrapper:
        stream = super()._open()
        faulthandler.enable(stream)
        return stream

    def doRollover(self) -> None:
        faulthandler.disable()  # it must not write into a file that is closed
        super().doRollover()

    def close(self) -> None:
        faulthandler.disable()
        super().close()


def log_dir() -> Path:
    """The folder of the log files, next to the settings."""
    return config_dir() / "logs"


def log_files() -> list[Path]:
    """The log files of all starts, the latest first."""
    try:
        return sorted(log_dir().glob("*.log"), reverse=True)
    except OSError:
        return []


def current_log() -> Path | None:
    """The log file of this start, if there is one."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, _LogFile):
            return Path(handler.baseFilename)
    return None


def start_logging() -> Path | None:
    """Record everything from now on, including errors that nobody expected.

    The log is a help and no condition: without a writable folder, the application
    works without it.
    """
    root = logging.getLogger()
    root.setLevel(logging.WARNING)  # other libraries have a lot to tell
    logging.getLogger("vibe_embroidery").setLevel(logging.DEBUG)
    formatter = logging.Formatter(_FORMAT)
    if sys.stderr is not None:  # there is none without a console on Windows
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        console.setFormatter(formatter)
        root.addHandler(console)
    logging.captureWarnings(True)
    sys.excepthook = _report
    threading.excepthook = _report_from_thread

    _remove_old_files()
    path = log_dir() / f"{time.strftime('%Y-%m-%d_%H-%M-%S')}_{os.getpid()}.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # File names on Linux may contain bytes that are no text.
        file = _LogFile(path, "a", _MOST_BYTES, 1, "utf-8", errors="backslashreplace")
    except OSError as error:
        log.warning("cannot write a log: %s", error)
        return None
    file.setFormatter(formatter)
    root.addHandler(file)
    return path


def _remove_old_files() -> None:
    for old in log_files()[_KEPT - 1 :]:
        for file in (old, old.with_name(f"{old.name}.1")):
            # Windows refuses as long as another window writes into the file.
            with contextlib.suppress(OSError):
                file.unlink(missing_ok=True)


def _report(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, trace)
    else:
        log.critical("unexpected error", exc_info=(kind, error, trace))


def _report_from_thread(arguments: threading.ExceptHookArgs) -> None:
    if arguments.exc_value is not None and arguments.exc_type is not SystemExit:
        _report(arguments.exc_type, arguments.exc_value, arguments.exc_traceback)
