"""Start of the graphical application."""

from __future__ import annotations

import argparse
import logging
import os
import platform
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import scipy
import shapely
from PySide6.QtCore import QMessageLogContext, QTimer, QtMsgType, qInstallMessageHandler, qVersion
from PySide6.QtWidgets import QApplication

from vibe_embroidery import APP_ID, APP_NAME, __version__
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.logfile import start_logging
from vibe_embroidery.lettering.monogram import build_monogram
from vibe_embroidery.ui import i18n, theme
from vibe_embroidery.ui.icons import app_icon
from vibe_embroidery.ui.main_window import MainWindow
from vibe_embroidery.ui.monogram_dialog import default_spec

log = logging.getLogger(__name__)

_SELF_TEST_SECONDS = 60
_QT_LEVELS = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vibe-embroidery", description=APP_NAME)
    parser.add_argument("file", nargs="?", type=Path, help="project, embroidery file or picture")
    parser.add_argument(
        "--language", choices=sorted(i18n.LANGUAGES), help="user interface language"
    )
    parser.add_argument(
        "--self-test", type=Path, metavar="PNG",
        help="create a monogram, save a picture of the window and quit",
    )  # fmt: skip
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser


def _self_test(application: QApplication, window: MainWindow, target: Path) -> None:
    """Prove that a finished package works: window, stitches, drawing and saving."""
    deadline = time.monotonic() + _SELF_TEST_SECONDS
    window.add_elements(build_monogram(default_spec(window.session.document)), "ABC", "test")
    timer = QTimer(window, interval=100)

    def look() -> None:
        ready = len(window.session.plan) > 0 and not window.canvas.busy
        if not ready and time.monotonic() < deadline:
            return
        timer.stop()
        saved = window.grab().save(str(target))
        window.session.mark_saved(target)
        window.close()
        application.exit(0 if ready and saved else 1)

    timer.timeout.connect(look)
    timer.start()


def _log_qt_message(kind: QtMsgType, context: QMessageLogContext, text: str) -> None:
    logging.getLogger("qt").log(_QT_LEVELS.get(kind, logging.WARNING), "%s", text)


def _log_surroundings(application: QApplication, config: Config) -> None:
    """Everything that is needed to repeat a fault on another computer."""
    log.info("%s %s on %s", APP_NAME, __version__, platform.platform())
    log.debug(
        "Python %s, Qt %s, NumPy %s, SciPy %s, Shapely %s with GEOS %s, bundled: %s",
        platform.python_version(), qVersion(), np.__version__, scipy.__version__,
        shapely.__version__, shapely.geos_version_string, hasattr(sys, "frozen"),
    )  # fmt: skip
    screens = [(*s.size().toTuple(), s.devicePixelRatio()) for s in application.screens()]
    log.debug("display %s, screens %s", application.platformName(), screens)
    log.debug(
        "language %s, theme %s, hoop %s, fabric %s, hoop codes %s",
        i18n.language(), config.theme, config.hoop_id, config.fabric_id, config.hoop_codes,
    )  # fmt: skip


def _release_libraries() -> None:
    """Undo the library path of the bundled application on Linux.

    It has done its duty when the program runs. Programs that are started from here, for
    example the file manager, must not load the libraries of the bundle.
    """
    if hasattr(sys, "frozen"):
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            os.environ["LD_LIBRARY_PATH"] = original


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    start_logging()
    _release_libraries()
    qInstallMessageHandler(_log_qt_message)
    application = QApplication([sys.argv[0]])
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)
    application.setDesktopFileName(APP_ID)
    application.setWindowIcon(app_icon())
    config = Config.load()
    i18n.install(application, options.language or config.language)
    _log_surroundings(application, config)
    theme.apply_theme(application, config.theme)
    window = MainWindow(config)
    window.show()
    if options.self_test is not None:
        _self_test(application, window, options.self_test)
    elif options.file is not None:
        # The window appears first, so that messages have something to belong to.
        QTimer.singleShot(0, lambda: window.open_file(options.file))
    status = application.exec()
    log.info("end, status %d", status)
    qInstallMessageHandler(None)
    return status
