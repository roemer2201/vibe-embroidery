"""Playback of the stitches in sewing order."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.stitchplan import ColourBlock, Role, StitchPlan
from vibe_embroidery.ui import theme
from vibe_embroidery.ui.i18n import integer, tr
from vibe_embroidery.ui.icons import icon

_BASE_SPEED = 600 / 60.0  # stitches per second at normal machine speed
_SPEEDS = (1, 5, 20, 50, 100, 300)

ROLE_TEXTS = {
    Role.PLACEMENT: "Placement line: afterwards lay the fabric on it",
    Role.TACKDOWN: "Tack-down line: afterwards cut off the excess fabric",
    Role.COVER: "Cover stitch over the edge of the fabric",
}


class ColourSlider(QWidget):
    """A slider whose track shows the thread colours in sewing order."""

    moved = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plan = StitchPlan()
        self._total = 0
        self._value = 0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(300, 26)

    def set_plan(self, plan: StitchPlan) -> None:
        self._plan = plan
        self._total = len(plan.flat)
        self._value = self._total
        self.update()

    @property
    def value(self) -> int:
        return self._value

    def set_value(self, value: int) -> None:
        self._value = min(max(value, 0), self._total)
        self.update()

    def _track(self) -> QRectF:
        return QRectF(8, self.height() / 2 - 5, max(1, self.width() - 16), 10)

    def _x(self, value: float) -> float:
        track = self._track()
        return track.left() + track.width() * value / max(1, self._total)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track()
        begin = 0
        for block in self._plan.colour_blocks:
            end = begin + block.stitches
            part = QRectF(self._x(begin), track.top(), self._x(end) - self._x(begin), 10)
            painter.fillRect(part, QColor(block.thread.hex))
            begin = end
        painter.setPen(QPen(theme.colour("border"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(track)
        if self._total:
            centre = QPointF(self._x(self._value), track.center().y())
            painter.setPen(QPen(QColor(theme.ACCENT), 2))
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(centre, 7, 7)
        painter.end()

    def _set_from_mouse(self, event: QMouseEvent) -> None:
        track = self._track()
        share = (event.position().x() - track.left()) / track.width()
        self._move(round(share * self._total))

    def _move(self, value: int) -> None:
        value = min(max(value, 0), self._total)
        if value != self._value:
            self.set_value(value)
            self.moved.emit(value)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._set_from_mouse(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._set_from_mouse(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._move(self._value + (10 if event.angleDelta().y() > 0 else -10))
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {
            Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Down: -10, Qt.Key.Key_Up: 10,
            Qt.Key.Key_PageDown: -100, Qt.Key.Key_PageUp: 100,
            Qt.Key.Key_Home: -self._total, Qt.Key.Key_End: self._total,
        }  # fmt: skip
        if event.key() in steps:
            self._move(self._value + steps[Qt.Key(event.key())])
        else:
            super().keyPressEvent(event)


class SimulationBar(QWidget):
    """Buttons, slider and speed for watching how a design is sewn."""

    position_changed = Signal(object)  # number of stitches or None for all

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plan = StitchPlan()
        self._exact = 0.0
        self._moment = 0.0
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)

        self._first = self._button("first", tr("Previous colour"), lambda: self._jump(-1))
        self._play = self._button("play", tr("Play"), self.toggle)
        self._last = self._button("last", tr("Next colour"), lambda: self._jump(1))
        self._slider = ColourSlider()
        self._slider.setToolTip(tr("Shows the design up to this stitch"))
        self._slider.moved.connect(self._slider_moved)
        self._count = QLabel()
        self._count.setMinimumWidth(
            self._count.fontMetrics().horizontalAdvance("000.000 / 000.000")
        )
        self._count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._speed = QComboBox()
        self._speed.setToolTip(tr("Speed compared to the machine at 600 stitches per minute"))
        for speed in _SPEEDS:
            self._speed.addItem(f"{speed}x", speed)
        self._speed.setCurrentIndex(3)
        self._colour = QLabel()
        self._colour.setProperty("role", "hint")
        self._colour.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout()
        row.addWidget(self._first)
        row.addWidget(self._play)
        row.addWidget(self._last)
        row.addWidget(self._slider, 1)
        row.addWidget(self._count)
        row.addWidget(self._speed)
        # A line of its own that is always there: nothing may move while dragging.
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self._colour)
        self._show()

    def _button(self, name: str, text: str, action: object) -> QToolButton:
        button = QToolButton()
        button.setIcon(icon(name))
        button.setToolTip(text)
        button.setAccessibleName(text)
        button.clicked.connect(action)
        return button

    def refresh_icons(self) -> None:
        self._first.setIcon(icon("first"))
        self._last.setIcon(icon("last"))
        self._show()

    # State -------------------------------------------------------------------------

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    @property
    def position(self) -> int | None:
        """Number of stitches shown, None if the whole design is shown."""
        total = len(self._plan.flat)
        return None if self._slider.value >= total and not self.playing else self._slider.value

    def set_plan(self, plan: StitchPlan) -> None:
        """Show a changed design; the playback ends."""
        self.pause()
        self._plan = plan
        self._slider.set_plan(plan)
        self._show()
        self.position_changed.emit(None)

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        total = len(self._plan.flat)
        if total == 0:
            return
        if self._slider.value >= total:
            self._slider.set_value(0)
        self._exact = float(self._slider.value)
        self._moment = time.monotonic()
        self._timer.start()
        self._show()
        self.position_changed.emit(self._slider.value)

    def pause(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._show()

    def show_all(self) -> None:
        """End the simulation."""
        self.pause()
        self._slider.set_value(len(self._plan.flat))
        self._show()
        self.position_changed.emit(None)

    def _tick(self) -> None:
        now = time.monotonic()
        self._exact += _BASE_SPEED * self._speed.currentData() * min(0.2, now - self._moment)
        self._moment = now
        self._slider.set_value(int(self._exact))
        if self._exact >= len(self._plan.flat):
            self._timer.stop()
        self._show()
        self.position_changed.emit(self.position)

    def _slider_moved(self, value: int) -> None:
        self._exact = float(value)
        self._show()
        self.position_changed.emit(self.position)

    def _jump(self, direction: int) -> None:
        """Go to the beginning of the previous or next colour."""
        borders = [0]
        for block in self._plan.colour_blocks:
            borders.append(borders[-1] + block.stitches)
        value = self._slider.value
        if direction > 0:
            target = next((b for b in borders if b > value), borders[-1])
        else:
            target = next((b for b in reversed(borders) if b < value), 0)
        self._slider.set_value(target)
        self._slider_moved(target)

    def _current(self) -> tuple[int, ColourBlock] | None:
        end = 0
        for number, block in enumerate(self._plan.colour_blocks, start=1):
            end += block.stitches
            if self._slider.value <= end:
                return number, block
        return None

    def _show(self) -> None:
        total = len(self._plan.flat)
        self.setEnabled(total > 0)
        self._play.setIcon(icon("pause" if self.playing else "play"))
        self._play.setToolTip(tr("Pause") if self.playing else tr("Play"))
        self._count.setText(f"{integer(self._slider.value)} / {integer(total)}")
        current = self._current()
        if self.position is None or current is None:
            self._colour.setText(tr("Play shows how the design is sewn, stitch by stitch."))
            return
        number, block = current
        text = tr(
            "Colour {number} of {count}: {name}",
            number=number,
            count=len(self._plan.colour_blocks),
            name=" ".join(p for p in (tr(block.thread.name), block.thread.code) if p),
        )
        if block.role in ROLE_TEXTS:
            text += "   -   " + tr(ROLE_TEXTS[block.role])
        self._colour.setText(text)
