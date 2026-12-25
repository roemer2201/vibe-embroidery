"""Small building blocks used by several windows."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterable, Sequence

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery import APP_NAME
from vibe_embroidery.core.threads import Thread, janome_chart
from vibe_embroidery.ui.i18n import tr
from vibe_embroidery.ui.icons import icon, swatch

log = logging.getLogger(__name__)


def thread_label(thread: Thread) -> str:
    """Name and number of a thread for display."""
    text = " ".join(part for part in (tr(thread.name) if thread.name else "", thread.code) if part)
    return text or thread.hex


class ThreadDialog(QDialog):
    """Choose a thread from the Janome chart or any other colour."""

    def __init__(
        self, current: Thread, used: Sequence[Thread] = (), parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Choose a thread"))
        self.thread_colour = current
        self._search = QLineEdit(placeholderText=tr("Search by name or number"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter)
        self._list = QListWidget()
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._list.setIconSize(QSize(42, 30))
        self._list.setGridSize(QSize(124, 80))
        self._list.itemDoubleClicked.connect(self.accept)
        self._list.currentItemChanged.connect(self._chosen)
        chart = janome_chart()
        extra = [t for t in _unique(used) if not any(t == c for c in chart)]
        for thread in (*extra, *chart):
            name = tr(thread.name) if thread.name else thread.hex
            item = QListWidgetItem(swatch(thread.hex, 30), f"{name}\n{thread.code}")
            item.setData(Qt.ItemDataRole.UserRole, thread)
            item.setToolTip(f"{thread_label(thread)}\n{thread.hex}")
            self._list.addItem(item)
            if thread == current or (thread.same_colour(current) and self._list.currentRow() < 0):
                self._list.setCurrentItem(item)
        other = QPushButton(tr("Other colour..."))
        other.clicked.connect(self._other)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.addButton(other, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._search)
        layout.addWidget(self._list)
        layout.addWidget(buttons)
        self.resize(690, 580)

    def _chosen(self, item: QListWidgetItem | None) -> None:
        if item is not None:
            self.thread_colour = item.data(Qt.ItemDataRole.UserRole)

    def _filter(self, text: str) -> None:
        words = text.lower().split()
        for row in range(self._list.count()):
            item = self._list.item(row)
            item.setHidden(not all(word in item.text().lower() for word in words))

    def _other(self) -> None:
        colour = QColorDialog.getColor(QColor(self.thread_colour.hex), self)
        if colour.isValid():
            self.thread_colour = Thread((colour.red(), colour.green(), colour.blue()))
            self.accept()

    @staticmethod
    def choose(
        current: Thread, used: Sequence[Thread] = (), parent: QWidget | None = None
    ) -> Thread | None:
        dialog = ThreadDialog(current, used, parent)
        return dialog.thread_colour if dialog.exec() else None


def _unique(threads: Iterable[Thread]) -> list[Thread]:
    return list(dict.fromkeys(threads))


class ThreadButton(QToolButton):
    """Shows a thread and lets the user choose another one."""

    changed = Signal(object)

    def __init__(self, thread: Thread, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(20, 18))
        self.setProperty("role", "field")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.used: Sequence[Thread] = ()
        self._thread = thread
        self.set_thread(thread)
        self.clicked.connect(self._choose)

    @property
    def thread_colour(self) -> Thread:
        return self._thread

    def set_thread(self, thread: Thread) -> None:
        self._thread = thread
        self.setIcon(swatch(thread.hex, 22))
        self.setText(thread_label(thread))
        self.setToolTip(tr("Thread: {name}", name=thread_label(thread)))

    def _choose(self) -> None:
        chosen = ThreadDialog.choose(self._thread, self.used, self)
        if chosen is not None and chosen != self._thread:
            self.set_thread(chosen)
            self.changed.emit(chosen)


class ColourButton(QToolButton):
    """Shows a colour of fabric and lets the user choose another one."""

    changed = Signal(str)

    def __init__(self, colour: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setIconSize(QSize(34, 18))
        self.setProperty("role", "field")
        self._colour = colour
        self.set_colour(colour)
        self.setToolTip(tr("Colour of the fabric"))
        self.clicked.connect(self._choose)

    @property
    def colour(self) -> str:
        return self._colour

    def set_colour(self, colour: str) -> None:
        self._colour = colour
        self.setIcon(swatch(colour, 26))

    def _choose(self) -> None:
        colour = QColorDialog.getColor(QColor(self._colour), self)
        if colour.isValid() and colour.name() != self._colour:
            self.set_colour(colour.name())
            self.changed.emit(colour.name())


class Millimetres(QDoubleSpinBox):
    """A number field in millimetres that leaves the mouse wheel to the surroundings."""

    def __init__(
        self,
        low: float,
        high: float,
        value: float = 0.0,
        step: float = 1.0,
        decimals: int = 1,
        suffix: str = " mm",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setRange(low, high)
        self.setDecimals(decimals)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setValue(value)
        self.setKeyboardTracking(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:
        """Narrow panels may squeeze the field as long as a usual number is readable."""
        text = self.fontMetrics().horizontalAdvance(f"-00.0{self.suffix()}")
        return QSize(text + 42, super().minimumSizeHint().height())

    def wheelEvent(self, event: object) -> None:
        event.ignore()  # type: ignore[attr-defined]


class OptionalMillimetres(Millimetres):
    """A number field that can also be left to the preset of the fabric."""

    edited = Signal(object)  # value or None

    def __init__(
        self, low: float, high: float, step: float, decimals: int, suffix: str = " mm"
    ) -> None:
        # One step below the smallest value stands for "automatic".
        super().__init__(low - step, high, low - step, step, decimals, suffix)
        self._low = low
        self.setSpecialValueText(tr("Automatic"))
        self.valueChanged.connect(lambda _: self.edited.emit(self.optional_value))

    @property
    def optional_value(self) -> float | None:
        return None if self.value() < self._low - 1e-9 else round(self.value(), 4)

    def set_optional(self, value: float | None) -> None:
        self.blockSignals(True)
        self.setValue(self.minimum() if value is None else value)
        self.blockSignals(False)


class Choice(QComboBox):
    """A combo box whose entries carry values."""

    chosen = Signal(object)

    def __init__(
        self, entries: Iterable[tuple[object, str]] = (), parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._values: list[object] = []
        self.set_entries(entries)
        self.activated.connect(lambda index: self.chosen.emit(self._values[index]))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_entries(self, entries: Iterable[tuple[object, str]]) -> None:
        self.clear()
        self._values = []
        for value, text in entries:
            self._values.append(value)
            self.addItem(text)

    @property
    def value(self) -> object:
        index = self.currentIndex()
        return self._values[index] if 0 <= index < len(self._values) else None

    def set_value(self, value: object) -> None:
        self.setCurrentIndex(self._values.index(value) if value in self._values else -1)

    def wheelEvent(self, event: object) -> None:
        event.ignore()  # type: ignore[attr-defined]


class OptionColumn(QScrollArea):
    """A scrolling column of options that is always wide enough for its content."""

    def __init__(self, content: QWidget, least: int = 400) -> None:
        super().__init__()
        self._least = least
        self._content = content
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(content)
        content.installEventFilter(self)
        self._adapt()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._content and event.type() == QEvent.Type.LayoutRequest:
            self._adapt()
        return super().eventFilter(watched, event)

    def _adapt(self) -> None:
        bar = self.verticalScrollBar().sizeHint().width()
        width = max(self._least, self._content.minimumSizeHint().width() + bar + 2)
        if width != self.maximumWidth():
            self.setFixedWidth(width)


def push_button(text: str, symbol: str = "") -> QPushButton:
    """A button that the enter key does not trigger by accident."""
    button = QPushButton(text)
    if symbol:
        button.setIcon(icon(symbol))
    button.setAutoDefault(False)
    return button


def show_warning(parent: QWidget, text: str) -> None:
    """Tell the user about a problem and note it in the log, with its cause if there is one."""
    log.warning("message: %s", " ".join(text.split()), exc_info=sys.exc_info()[0] is not None)
    QMessageBox.warning(parent, APP_NAME, text)


def fit_height(dialog: QDialog, width: int) -> None:
    """Make a dialog tall enough for texts that wrap at this width."""
    layout = dialog.layout()
    height = layout.totalHeightForWidth(width) if layout and layout.hasHeightForWidth() else 0
    dialog.setMinimumWidth(width)
    dialog.resize(width, max(height, dialog.sizeHint().height()))


def hint(text: str) -> QLabel:
    """A short explanation in a quiet colour."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "hint")
    return label


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "heading")
    return label
