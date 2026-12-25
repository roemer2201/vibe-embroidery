"""Shows the log, so that a fault can be described with all details."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDateTime, QLocale, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.logfile import current_log, log_dir, log_files
from vibe_embroidery.ui.i18n import error_text, tr
from vibe_embroidery.ui.widgets import Choice, hint, push_button

_MOST = 400_000  # characters on display, the end is the interesting part


def _title(path: Path, current: bool) -> str:
    """When the application was started; file names begin with date and time."""
    text, moment = path.stem, QDateTime.fromString(path.name[:19], "yyyy-MM-dd_HH-mm-ss")
    if moment.isValid():
        date = QLocale().toString(moment.date(), QLocale.FormatType.ShortFormat)
        text = f"{date}  {moment.time().toString('HH:mm:ss')}"
    return tr("{time} (this window)", time=text) if current else text


class LogDialog(QDialog):
    """The text of a log file, with the logs of earlier starts to choose from."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Log"))
        current, files = current_log(), log_files()
        self.choice = Choice((path, _title(path, path == current)) for path in files)
        self.choice.set_value(current if current in files else next(iter(files), None))
        self.choice.chosen.connect(self._show)
        folder = push_button(tr("Open the folder"), "open")
        folder.clicked.connect(self._open_folder)
        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Start of the application:")))
        top.addWidget(self.choice, 1)
        top.addWidget(folder)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))

        self.copy_button = push_button(tr("Copy everything"), "duplicate")
        self.copy_button.clicked.connect(self._copy)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self.copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.text, 1)
        layout.addWidget(
            hint(
                tr(
                    "The log contains names and folders of your files. It stays on this computer. "
                    "Look through it before you pass it on."
                )
            )
        )
        layout.addWidget(buttons)
        self.resize(980, 620)
        self._show(self.choice.value)

    def _show(self, path: object) -> None:
        content = ""
        if isinstance(path, Path):
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as error:
                content = error_text(error)
        if len(content) > _MOST:
            content = "[...]\n" + content[-_MOST:].partition("\n")[2]
        self.text.setPlainText(content or tr("There is no log."))
        self.text.moveCursor(QTextCursor.MoveOperation.End)
        self.text.moveCursor(QTextCursor.MoveOperation.StartOfLine)
        self.copy_button.setEnabled(bool(content))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text.toPlainText())

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir())))
