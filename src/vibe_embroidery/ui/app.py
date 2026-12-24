"""Start of the graphical application."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtWidgets import QApplication

from vibe_embroidery import APP_ID, APP_NAME, __version__
from vibe_embroidery.core.config import Config
from vibe_embroidery.ui import i18n, theme
from vibe_embroidery.ui.main_window import MainWindow


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vibe-embroidery", description=APP_NAME)
    parser.add_argument("file", nargs="?", type=Path, help="project, embroidery file or picture")
    parser.add_argument(
        "--language", choices=sorted(i18n.LANGUAGES), help="user interface language"
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    application = QApplication([sys.argv[0]])
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)
    application.setDesktopFileName(APP_ID)
    config = Config.load()
    i18n.install(application, options.language or config.language)
    theme.apply_theme(application, config.theme)
    window = MainWindow(config)
    window.show()
    if options.file is not None:
        window.open_file(options.file)
    return application.exec()
