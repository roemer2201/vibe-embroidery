"""Start of the graphical application."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from vibe_embroidery import APP_ID, APP_NAME, __version__
from vibe_embroidery.core.config import Config
from vibe_embroidery.lettering.monogram import build_monogram
from vibe_embroidery.ui import i18n, theme
from vibe_embroidery.ui.icons import app_icon
from vibe_embroidery.ui.main_window import MainWindow
from vibe_embroidery.ui.monogram_dialog import default_spec

_SELF_TEST_SECONDS = 60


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


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    application = QApplication([sys.argv[0]])
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)
    application.setDesktopFileName(APP_ID)
    application.setWindowIcon(app_icon())
    config = Config.load()
    i18n.install(application, options.language or config.language)
    theme.apply_theme(application, config.theme)
    window = MainWindow(config)
    window.show()
    if options.self_test is not None:
        _self_test(application, window, options.self_test)
    elif options.file is not None:
        # The window appears first, so that messages have something to belong to.
        QTimer.singleShot(0, lambda: window.open_file(options.file))
    return application.exec()
