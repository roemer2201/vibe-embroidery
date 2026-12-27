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
        self.show_all = push_button(tr("Show entire log"))
        self.show_all.clicked.connect(self._show_all)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self.show_all, QDialogButtonBox.ButtonRole.ActionRole)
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
        self._content = ""
        message = tr("There is no log.")
        if isinstance(path, Path):
            try:
                previous = path.with_suffix(".log.1")
                before = ""
                if not previous.is_symlink() and previous.is_file():
                    before = previous.read_text(encoding="utf-8", errors="replace")
                self._content = before + path.read_text(encoding="utf-8", errors="replace")
            except OSError as error:
                message = error_text(error)
        self.copy_button.setEnabled(bool(self._content))
        truncated = len(self._content) > _MOST
        self.show_all.setVisible(truncated)
        text = self._content or message
        if truncated:
            tail = text[-_MOST:]
            if text[-_MOST - 1] != "\n":
                tail = tail.partition("\n")[2] or tail
            text = "[...]\n" + tail
        self._display(text)

    def _show_all(self) -> None:
        self.show_all.hide()
        self._display(self._content)

    def _display(self, text: str) -> None:
        self.text.setPlainText(text)
        self.text.moveCursor(QTextCursor.MoveOperation.End)
        self.text.moveCursor(QTextCursor.MoveOperation.StartOfLine)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._content)

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir())))
