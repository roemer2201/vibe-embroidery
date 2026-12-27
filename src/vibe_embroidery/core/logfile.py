"""The log: what the application did and what went wrong, for finding faults later.

Every start writes a file of its own. Two open windows then do not get in each other's
way, and the log of a start that crashed is still there afterwards. The files stay on the
computer of the user; they contain names and folders of files, but no texts of monograms.
"""

from __future__ import annotations

import contextlib
import errno
import faulthandler
import itertools
import logging
import os
import re
import sys
import threading
import time
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import Literal

from vibe_embroidery.core.config import config_dir

if os.name == "posix":
    import fcntl

    _NO_LOCKS = {errno.ENOSYS, errno.ENOLCK, errno.EOPNOTSUPP, errno.ENOTSUP}

_KEPT = 10  # starts
_MOST_BYTES = 2_000_000  # per file; one older part of the same start is kept as well
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
_LOG_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_\d+(?:_\d+)?\.log", re.ASCII)

log = logging.getLogger(__name__)


class _LogFile(RotatingFileHandler):
    """A log file that also receives the last words of a crash in native code."""

    # Never append to a different start, even on a shared file system.
    _opening: Literal["x", "a"] = "x"

    def _open(self) -> TextIOWrapper:
        stream = open(  # noqa: SIM115 - FileHandler owns the stream until rollover or close.
            self.baseFilename,
            self._opening,
            encoding=self.encoding,
            errors=self.errors,
            newline="\n",  # keep the byte count the same on Windows and Linux
            opener=lambda path, flags: os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600),
        )
        try:
            if os.name == "posix":
                # Another instance must not unlink our log while we are still writing. Some
                # network file systems have no locks, there the log itself matters more.
                with contextlib.suppress(OSError):
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            faulthandler.enable(stream)
        except BaseException:
            stream.close()
            raise
        self._opening = "a"  # from now on, the file is ours
        return stream

    def format(self, record: logging.LogRecord) -> str:
        """Even a single exceptionally long message must fit into one file."""
        text = super().format(record)
        encoded = text.encode("utf-8", "backslashreplace")
        limit = self.maxBytes - len(self.terminator)
        if len(encoded) <= limit:
            return text
        marker = " [...]"
        return encoded[: limit - len(marker)].decode("utf-8", "ignore") + marker

    def shouldRollover(self, record: logging.LogRecord) -> bool:
        """RotatingFileHandler normally counts characters, not the bytes on disk."""
        if self.stream is None:
            self.stream = self._open()
        position = self.stream.tell()
        message = super().format(record) + self.terminator
        return (
            position > 0
            and position + len(message.encode("utf-8", "backslashreplace")) > self.maxBytes
        )

    def doRollover(self) -> None:
        faulthandler.disable()  # it must not write into a file that is closed
        try:
            super().doRollover()
        except OSError:
            # Windows does not rename a file that another program has open. The log goes on
            # in the same file then, one that is too long is better than none.
            self.stream = self._open()

    def close(self) -> None:
        faulthandler.disable()
        super().close()


def log_dir() -> Path:
    """The folder of the log files, next to the settings."""
    return config_dir().absolute() / "logs"


def log_files() -> list[Path]:
    """The log files of all starts, the latest first."""
    try:
        files = (
            p
            for p in log_dir().glob("*.log")
            if _LOG_NAME.fullmatch(p.name) and not p.is_symlink() and p.is_file()
        )
        return sorted(files, reverse=True)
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
    if (active := current_log()) is not None:
        return active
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

    stem = f"{time.strftime('%Y-%m-%d_%H-%M-%S')}_{os.getpid()}"
    path = log_dir() / f"{stem}.log"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for number in itertools.count(1):
            try:
                # File names on Linux may contain bytes that are no text.
                file = _LogFile(path, "a", _MOST_BYTES, 1, "utf-8", errors="backslashreplace")
                break
            except FileExistsError:
                path = path.with_name(f"{stem}_{number}.log")
    except OSError as error:
        log.warning("cannot write a log: %s", error)
        return None
    file.setFormatter(formatter)
    root.addHandler(file)
    _remove_old_files()
    return path


def _writer_may_be_running(path: Path) -> bool:
    """Best effort for local writers when the file system has no locks."""
    pid = int(path.stem.split("_")[2])
    if os.name != "posix" or pid <= 0:
        return True
    try:
        os.kill(pid, 0)  # check for the process without sending a signal
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:
        return True  # cannot establish that the process is gone
    return True


def _remove_old_files() -> None:
    active = current_log()
    for old in log_files()[_KEPT:]:
        if old == active:
            continue
        with contextlib.suppress(OSError):
            if os.name == "posix":
                with old.open("rb") as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except OSError as error:
                        if error.errno not in _NO_LOCKS or _writer_may_be_running(old):
                            continue
                    old.unlink()
            else:
                # Windows refuses to remove the open file.
                old.unlink()
            # Keep both parts when the main file is still in use.
            old.with_suffix(".log.1").unlink(missing_ok=True)


def _report(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, trace)
    else:
        log.critical("unexpected error", exc_info=(kind, error, trace))


def _report_from_thread(arguments: threading.ExceptHookArgs) -> None:
    if arguments.exc_value is not None and arguments.exc_type is not SystemExit:
        _report(arguments.exc_type, arguments.exc_value, arguments.exc_traceback)
