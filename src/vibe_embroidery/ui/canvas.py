"""The drawing area: hoop, stitches, selection and direct manipulation."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFocusEvent,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget
from shapely.geometry import Point

from vibe_embroidery.core.elements import (
    IDENTITY,
    Element,
    ShapeElement,
    rotation,
    scaling,
    translation,
)
from vibe_embroidery.core.stitchplan import Bounds
from vibe_embroidery.digitize.planner import Cancelled
from vibe_embroidery.ui import theme
from vibe_embroidery.ui.i18n import number, tr
from vibe_embroidery.ui.renderer import RenderOptions, Scene, fit_rect, paint, shape_path
from vibe_embroidery.ui.session import Session
from vibe_embroidery.ui.worker import Worker

_MIN_SCALE, _MAX_SCALE = 0.3, 120.0
_HANDLES = {
    "nw": (0.0, 0.0), "n": (0.5, 0.0), "ne": (1.0, 0.0), "e": (1.0, 0.5),
    "se": (1.0, 1.0), "s": (0.5, 1.0), "sw": (0.0, 1.0), "w": (0.0, 0.5),
}  # fmt: skip
_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
    "rotate": Qt.CursorShape.PointingHandCursor,
}  # fmt: skip
_OUTLINED = 4  # beyond this number of selected elements only the box is shown
_OVERLAY_DELAY = 150  # milliseconds until outlines replace stitches that are not ready


@dataclass
class _Frame:
    """A finished drawing of the stitches together with the view it was made for."""

    image: QImage
    scene: Scene
    scale: float
    origin: QPointF  # where the middle of the hoop lies in the image
    options: RenderOptions
    last: int


@dataclass
class _Drag:
    kind: str  # pan, move, scale, rotate, band
    start: QPointF
    handle: str = ""
    bounds: Bounds | None = None
    offset: QPointF = field(default_factory=QPointF)
    matrix: np.ndarray = field(default_factory=IDENTITY.copy)
    current: QPointF = field(default_factory=QPointF)
    started: bool = False
    text: str = ""
    guides: str = ""


class Canvas(QWidget):
    """Shows the design of a session and lets the user select, move and resize parts."""

    hovered = Signal(object)  # position in millimetres or None
    files_dropped = Signal(object)  # list of paths
    edit_requested = Signal(str)  # id of a group the user wants to edit

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._scale = 3.0
        self._offset = QPointF()
        self._fitted = True  # the view still shows the whole hoop
        self._options = RenderOptions()
        self._show_grid = True
        self._show_hoop = True
        self._position: int | None = None  # simulation: number of stitches shown
        self._frame: _Frame | None = None
        self._drag: _Drag | None = None
        self._space = False
        self._outdated = False  # outlines are shown for elements without stitches
        self._paths: dict[str, tuple[Element, QPainterPath]] = {}
        self._painter = Worker("canvas", self)
        self._painter.finished.connect(self._frame_arrived)
        self._refresh_timer = QTimer(self, interval=12, singleShot=True)
        self._refresh_timer.timeout.connect(self._request_frame)
        self._overlay_timer = QTimer(self, interval=_OVERLAY_DELAY, singleShot=True)
        self._overlay_timer.timeout.connect(self._show_outlines)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        session.document_changed.connect(self._document_changed)
        session.selection_changed.connect(self.update)
        session.plan_changed.connect(self._plan_changed)

    def stop(self) -> None:
        self._painter.stop()

    @property
    def busy(self) -> bool:
        """True while the picture on the screen is not up to date."""
        return self._session.busy or self._painter.busy or self._refresh_timer.isActive()

    # Options -----------------------------------------------------------------

    @property
    def options(self) -> RenderOptions:
        return self._options

    def set_options(self, options: RenderOptions) -> None:
        self._options = options
        self._refresh()

    def set_grid(self, visible: bool) -> None:
        self._show_grid = visible
        self.update()

    def set_hoop(self, visible: bool) -> None:
        self._show_hoop = visible
        self.update()

    def set_position(self, position: int | None) -> None:
        """Show only the first stitches; ``None`` shows all of them."""
        self._position = position
        frame = self._frame
        wanted = self._last()
        if (
            frame is not None
            and frame.scene is self._session.scene
            and 0 <= wanted - frame.last <= 5000
            and not self._painter.busy
        ):
            self._advance(frame, wanted)
            self.update()
        else:
            self._refresh()

    # View ----------------------------------------------------------------------

    @property
    def scale(self) -> float:
        """Pixels per millimetre."""
        return self._scale

    def to_screen(self, x: float, y: float) -> QPointF:
        return QPointF(x * self._scale + self._offset.x(), y * self._scale + self._offset.y())

    def to_mm(self, point: QPointF) -> tuple[float, float]:
        return (
            (point.x() - self._offset.x()) / self._scale,
            (point.y() - self._offset.y()) / self._scale,
        )

    def fit_hoop(self) -> None:
        """Show the whole hoop and everything outside of it."""
        hoop = self._session.document.hoop
        area = QRectF(-hoop.width / 2, -hoop.height / 2, hoop.width, hoop.height)
        bounds = self._session.document.bounds_of()
        if bounds is not None:
            area = area.united(QRectF(bounds.min_x, bounds.min_y, bounds.width, bounds.height))
        self._show(area, 34.0)
        self._fitted = True

    def fit_design(self) -> None:
        """Show the design as large as possible."""
        bounds = self._session.document.bounds_of(self._session.selection or None)
        if bounds is None:
            self.fit_hoop()
            return
        self._show(QRectF(bounds.min_x, bounds.min_y, bounds.width, bounds.height), 40.0)
        self._fitted = False

    def show_place(self, x: float, y: float) -> None:
        """Zoom in on a place in the design."""
        self._show(QRectF(x - 12.0, y - 12.0, 24.0, 24.0), 20.0)
        self._fitted = False

    def _show(self, area: QRectF, margin: float) -> None:
        self._scale, self._offset = fit_rect(area, self.size(), margin)
        self._scale = min(self._scale, _MAX_SCALE)
        self._refresh()

    def zoom(self, factor: float, centre: QPointF | None = None) -> None:
        """Zoom while the given point stays in place."""
        anchor = centre or QPointF(self.width() / 2, self.height() / 2)
        scale = min(max(self._scale * factor, _MIN_SCALE), _MAX_SCALE)
        ratio = scale / self._scale
        self._offset = anchor + (self._offset - anchor) * ratio
        self._scale = scale
        self._fitted = False
        self._refresh()

    def _pan(self, delta: QPointF) -> None:
        self._offset += delta
        self._fitted = False
        frame = self._frame
        if frame is None or not self._covered(frame):
            self._refresh()
        self.update()

    # Drawing in the background ----------------------------------------------------

    def _last(self) -> int:
        count = self._session.scene.count
        return count if self._position is None else min(self._position, count)

    def _refresh(self) -> None:
        self.update()
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _covered(self, frame: _Frame) -> bool:
        """True if the frame still fills the whole view."""
        if frame.scale != self._scale:
            return False
        ratio = frame.image.devicePixelRatio()
        shift = self._offset - frame.origin
        return (
            shift.x() <= 0.0
            and shift.y() <= 0.0
            and shift.x() + frame.image.width() / ratio >= self.width()
            and shift.y() + frame.image.height() / ratio >= self.height()
        )

    def _request_frame(self) -> None:
        if self.width() < 2 or self.height() < 2:
            return
        ratio = self.devicePixelRatioF()
        # A margin around the view keeps panning smooth.
        margin = QPointF(round(self.width() * 0.15), round(self.height() * 0.15))
        size = QSize(
            math.ceil((self.width() + 2 * margin.x()) * ratio),
            math.ceil((self.height() + 2 * margin.y()) * ratio),
        )
        origin = self._offset + margin
        scene, scale, options, last = self._session.scene, self._scale, self._options, self._last()

        def job(obsolete: Callable[[], bool]) -> _Frame:
            image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            frame = _Frame(image, scene, scale, origin, options, last)
            if not _draw(frame, 0, last, obsolete):
                raise Cancelled
            return frame

        self._painter.start(job)

    def _frame_arrived(self, frame: _Frame) -> None:
        self._frame = frame
        wanted = self._last()
        if frame.scene is self._session.scene and wanted > frame.last:
            self._advance(frame, wanted)  # the simulation went on in the meantime
        self.update()

    @staticmethod
    def _advance(frame: _Frame, last: int) -> None:
        if last > frame.last:
            _draw(frame, frame.last, last)
            frame.last = last

    def _document_changed(self) -> None:
        if not self._overlay_timer.isActive():
            self._overlay_timer.start()
        if self._fitted:
            self.fit_hoop()
        self.update()

    def _show_outlines(self) -> None:
        if self._session.planned is not self._session.document:
            self._outdated = True
            self.update()

    def _plan_changed(self) -> None:
        self._overlay_timer.stop()
        self._outdated = False
        self._refresh()

    # Painting -----------------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), theme.colour("canvas"))
        self._paint_hoop(painter)
        frame = self._frame
        if frame is not None:
            painter.save()
            zoom = self._scale / frame.scale
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, zoom != 1.0)
            painter.translate(self._offset)
            painter.scale(zoom, zoom)
            painter.drawImage(-frame.origin, frame.image)
            painter.restore()
        if self._outdated:
            self._paint_shapes(painter, self._changed(), IDENTITY)
        if self._position is None:
            self._paint_selection(painter)
        else:
            self._paint_needle(painter)
        painter.end()

    def _paint_hoop(self, painter: QPainter) -> None:
        document = self._session.document
        hoop = document.hoop
        corner = self.to_screen(-hoop.width / 2, -hoop.height / 2)
        size = hoop.width * self._scale, hoop.height * self._scale
        field_rect = QRectF(corner.x(), corner.y(), *size)
        fabric = QColor(document.background)
        if self._show_hoop:
            frame_width = min(16.0, max(5.0, 7.0 * self._scale))
            outer = field_rect.adjusted(-frame_width, -frame_width, frame_width, frame_width)
            painter.setPen(QPen(QColor(120, 126, 136), 1.0))
            painter.setBrush(QColor(206, 210, 217))
            painter.drawRoundedRect(outer, 1.6 * frame_width, 1.6 * frame_width)
        painter.setBrush(fabric)
        painter.setPen(QPen(QColor(140, 146, 156), 1.0))
        painter.drawRect(field_rect)
        if self._show_grid:
            painter.save()
            painter.setClipRect(field_rect)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            self._paint_grid(painter, hoop.width / 2, hoop.height / 2, fabric)
            painter.restore()

    def _paint_grid(self, painter: QPainter, half_x: float, half_y: float, fabric: QColor) -> None:
        dark = fabric.lightnessF() < 0.5
        line = QColor(255, 255, 255) if dark else QColor(0, 0, 0)
        step = 10.0 if self._scale >= 1.0 else 50.0
        for axis, half, other in ((0, half_x, half_y), (1, half_y, half_x)):
            for index in range(-int(half // step), int(half // step) + 1):
                value = index * step
                line.setAlpha(80 if index == 0 else 34 if round(value) % 50 == 0 else 16)
                painter.setPen(QPen(line, 1))
                if axis == 0:
                    painter.drawLine(self.to_screen(value, -other), self.to_screen(value, other))
                else:
                    painter.drawLine(self.to_screen(-other, value), self.to_screen(other, value))

    def _changed(self) -> list[Element]:
        """Visible elements whose stitches are not on the screen yet."""
        known = {id(e) for e in self._session.planned.elements}
        return [e for e in self._session.document.elements if e.visible and id(e) not in known]

    def _path(self, element: Element) -> QPainterPath:
        cached = self._paths.get(element.id)
        if cached is not None and cached[0] is element:
            return cached[1]
        if isinstance(element, ShapeElement):
            path = shape_path(element.geometry)
        else:
            path = QPainterPath()
            if sum(len(run) for run in element.runs) <= 20000:
                for run in element.runs:
                    path.moveTo(*run.points[0].tolist())
                    for x, y in run.points[1:].tolist():
                        path.lineTo(x, y)
            else:
                box = element.bounds
                path.addRect(QRectF(box.min_x, box.min_y, box.width, box.height))
        if len(self._paths) > 2000:
            self._paths.clear()
        self._paths[element.id] = (element, path)
        return path

    def _paint_shapes(
        self, painter: QPainter, elements: Iterable[Element], matrix: np.ndarray
    ) -> None:
        """Coloured areas instead of stitches, for parts that are being changed."""
        painter.save()
        painter.setTransform(self._transform(matrix))
        for element in elements:
            colour = QColor(element.thread.hex)
            path = self._path(element)
            if isinstance(element, ShapeElement) and element.is_area:
                if element.is_applique:
                    painter.fillPath(path, QColor(element.patch))
                    painter.strokePath(path, QPen(colour, element.settings.cover_width))
                else:
                    colour.setAlpha(215)
                    painter.fillPath(path, colour)
            else:
                painter.strokePath(path, QPen(colour, 0.4))
        painter.restore()

    def _transform(self, matrix: np.ndarray) -> QTransform:
        (a, b, x), (c, d, y) = matrix.tolist()
        view = QTransform(self._scale, 0.0, 0.0, self._scale, self._offset.x(), self._offset.y())
        return QTransform(a, c, b, d, x, y) * view

    def _paint_selection(self, painter: QPainter) -> None:
        accent = QColor(theme.ACCENT)
        drag = self._drag
        selected = self._selected()
        if drag is not None and drag.started and drag.kind in ("move", "scale", "rotate"):
            self._paint_shapes(painter, selected, drag.matrix)
            self._paint_box(painter, drag.matrix, accent, handles=False)
            self._paint_guides(painter, drag, accent)
            self._paint_note(painter, drag)
            return
        if selected:
            if len(selected) <= _OUTLINED:
                self._paint_outlines(painter, selected, accent)
            self._paint_box(painter, IDENTITY, accent, handles=True)
        if drag is not None and drag.kind == "band" and drag.started:
            fill = QColor(accent)
            fill.setAlpha(36)
            painter.setPen(QPen(accent, 1.0))
            painter.setBrush(fill)
            painter.drawRect(QRectF(drag.start, drag.current).normalized())

    def _paint_outlines(self, painter: QPainter, selected: list[Element], accent: QColor) -> None:
        """Mark single parts. A complete group needs no more than its box."""
        chosen = {e.id for e in selected}
        painter.setPen(QPen(accent, 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        view = self._transform(IDENTITY)
        for element in selected:
            family = self._family(element)
            if isinstance(element, ShapeElement) and (len(family) == 1 or family - chosen):
                painter.drawPath(view.map(self._path(element)))

    def _paint_box(
        self, painter: QPainter, matrix: np.ndarray, accent: QColor, handles: bool
    ) -> None:
        bounds = self._selection_bounds()
        if bounds is None:
            return
        rect = QRectF(bounds.min_x, bounds.min_y, bounds.width, bounds.height)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent, 1.0, Qt.PenStyle.DashLine))
        view = self._transform(matrix)
        painter.drawPolygon([view.map(corner) for corner in _corners(rect)])
        if not handles:
            return
        painter.setPen(QPen(accent, 1.4))
        painter.setBrush(QColor(255, 255, 255))
        points = self._handle_points(bounds)
        painter.drawLine(points["n"], points["rotate"])
        for name, point in points.items():
            if name == "rotate":
                painter.drawEllipse(point, 5.0, 5.0)
            else:
                painter.drawRect(QRectF(point.x() - 4.0, point.y() - 4.0, 8.0, 8.0))

    def _paint_guides(self, painter: QPainter, drag: _Drag, accent: QColor) -> None:
        hoop = self._session.document.hoop
        painter.setPen(QPen(accent, 1.0))
        if "x" in drag.guides:
            painter.drawLine(
                self.to_screen(0, -hoop.height / 2), self.to_screen(0, hoop.height / 2)
            )
        if "y" in drag.guides:
            painter.drawLine(self.to_screen(-hoop.width / 2, 0), self.to_screen(hoop.width / 2, 0))

    def _paint_note(self, painter: QPainter, drag: _Drag) -> None:
        metrics = painter.fontMetrics()
        box = QRectF(metrics.boundingRect(drag.text)).adjusted(-7, -4, 7, 4)
        box.moveTopLeft(drag.current + QPointF(16, 18))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(32, 36, 42, 225))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, drag.text)

    def _paint_needle(self, painter: QPainter) -> None:
        last = self._last()
        if last < 1:
            return
        x, y = self._session.scene.points[last - 1].tolist()
        point = self.to_screen(x, y)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for colour, width in ((QColor(255, 255, 255, 220), 3.6), (QColor(200, 30, 60), 1.6)):
            painter.setPen(QPen(colour, width))
            painter.drawEllipse(point, 7.0, 7.0)
            painter.drawLine(point + QPointF(-11, 0), point + QPointF(-4, 0))
            painter.drawLine(point + QPointF(4, 0), point + QPointF(11, 0))
            painter.drawLine(point + QPointF(0, -11), point + QPointF(0, -4))
            painter.drawLine(point + QPointF(0, 4), point + QPointF(0, 11))

    # Selection -----------------------------------------------------------------------

    def _selected(self) -> list[Element]:
        chosen = self._session.selection
        return [e for e in self._session.document.elements if e.id in chosen and e.visible]

    def _selection_bounds(self) -> Bounds | None:
        selected = self._selected()
        if not selected:
            return None
        return self._session.document.bounds_of(e.id for e in selected)

    def _handle_points(self, bounds: Bounds) -> dict[str, QPointF]:
        low = self.to_screen(bounds.min_x, bounds.min_y) - QPointF(7, 7)
        high = self.to_screen(bounds.max_x, bounds.max_y) + QPointF(7, 7)
        points = {
            name: QPointF(low.x() + fx * (high.x() - low.x()), low.y() + fy * (high.y() - low.y()))
            for name, (fx, fy) in _HANDLES.items()
        }
        points["rotate"] = points["n"] - QPointF(0, 24)
        return points

    def _handle_at(self, position: QPointF) -> str:
        bounds = self._selection_bounds()
        if bounds is None:
            return ""
        for name, point in self._handle_points(bounds).items():
            if abs(point.x() - position.x()) <= 7 and abs(point.y() - position.y()) <= 7:
                return name
        return ""

    def element_at(self, position: QPointF) -> Element | None:
        """The topmost element at a place on the screen."""
        x, y = self.to_mm(position)
        reach = 4.0 / self._scale
        point = Point(x, y)
        for element in reversed(self._session.document.elements):
            box = element.bounds
            if (
                not element.visible
                or not box.min_x - reach <= x <= box.max_x + reach
                or not box.min_y - reach <= y <= box.max_y + reach
            ):
                continue
            if isinstance(element, ShapeElement):
                extra = 0.0 if element.is_area else 0.5 * element.settings.line_width
                if element.geometry.distance(point) <= reach + extra:
                    return element
            elif any(_near(run.points, x, y, reach + 0.3) for run in element.runs):
                return element
        return None

    def _family(self, element: Element) -> set[str]:
        """The ids that belong together with an element."""
        if not element.group:
            return {element.id}
        return {e.id for e in self._session.document.group_members(element.group)}

    # Mouse and keyboard -----------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        button = event.button()
        if button == Qt.MouseButton.MiddleButton or (
            button == Qt.MouseButton.LeftButton and self._space
        ):
            self._drag = _Drag("pan", position, offset=QPointF(self._offset))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if self._position is not None:
            return  # the simulation is only watched
        if button == Qt.MouseButton.RightButton:
            hit = self.element_at(position)
            if hit is not None and hit.id not in self._session.selection:
                self._session.select(self._family(hit))
            return
        if button != Qt.MouseButton.LeftButton:
            return
        handle = self._handle_at(position)
        if handle:
            kind = "rotate" if handle == "rotate" else "scale"
            self._drag = _Drag(kind, position, handle, self._selection_bounds())
            return
        extend = bool(
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        hit = self.element_at(position)
        if hit is None:
            if not extend:
                self._session.select(())
            self._drag = _Drag("band", position)
            return
        family = self._family(hit)
        selection = self._session.selection
        if extend:
            self._session.select(selection - family if hit.id in selection else selection | family)
            return
        if hit.id not in selection:
            self._session.select(family)
        self._drag = _Drag("move", position, bounds=self._selection_bounds())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        self.hovered.emit(self.to_mm(position))
        drag = self._drag
        if drag is None:
            self._update_cursor(position)
            return
        if drag.kind == "pan":
            self._pan(drag.offset + position - drag.start - self._offset)
            return
        drag.current = position
        if not drag.started and (position - drag.start).manhattanLength() < 4:
            return
        drag.started = True
        modifiers = event.modifiers()
        if drag.kind == "move":
            self._drag_move(drag, modifiers)
        elif drag.kind == "scale":
            self._drag_scale(drag, modifiers)
        elif drag.kind == "rotate":
            self._drag_rotate(drag, modifiers)
        self.update()

    def _drag_move(self, drag: _Drag, modifiers: Qt.KeyboardModifier) -> None:
        delta = (drag.current - drag.start) / self._scale
        dx, dy = round(delta.x(), 1), round(delta.y(), 1)
        drag.guides = ""
        if drag.bounds is not None and not modifiers & Qt.KeyboardModifier.AltModifier:
            # Catch the middle of the hoop.
            x, y = drag.bounds.centre
            reach = 6.0 / self._scale
            if abs(x + dx) < reach:
                dx, drag.guides = -x, "x"
            if abs(y + dy) < reach:
                dy, drag.guides = -y, drag.guides + "y"
        drag.matrix = translation(dx, dy)
        drag.text = f"{number(dx)} / {number(dy)} mm"

    def _drag_scale(self, drag: _Drag, modifiers: Qt.KeyboardModifier) -> None:
        bounds = drag.bounds
        assert bounds is not None
        fx, fy = _HANDLES[drag.handle]
        width, height = max(bounds.width, 0.1), max(bounds.height, 0.1)
        delta = (drag.current - drag.start) / self._scale
        from_centre = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        gain = 2.0 if from_centre else 1.0
        sx = 1.0 + gain * (2.0 * fx - 1.0) * delta.x() / width if fx != 0.5 else 1.0
        sy = 1.0 + gain * (2.0 * fy - 1.0) * delta.y() / height if fy != 0.5 else 1.0
        if len(drag.handle) == 2 and not modifiers & Qt.KeyboardModifier.ShiftModifier:
            sx = sy = max(sx, sy)
        sx, sy = max(sx, 1.0 / width), max(sy, 1.0 / height)
        if from_centre:
            anchor = bounds.centre
        else:
            anchor = (bounds.min_x + (1.0 - fx) * width, bounds.min_y + (1.0 - fy) * height)
        drag.matrix = scaling(sx, sy, anchor)
        drag.text = f"{number(width * sx)} x {number(height * sy)} mm"

    def _drag_rotate(self, drag: _Drag, modifiers: Qt.KeyboardModifier) -> None:
        assert drag.bounds is not None
        x, y = self.to_mm(drag.current)
        cx, cy = drag.bounds.centre
        angle = math.degrees(math.atan2(y - cy, x - cx)) + 90.0
        angle = (angle + 180.0) % 360.0 - 180.0
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            angle = round(angle / 15.0) * 15.0
        else:
            nearest = round(angle / 45.0) * 45.0
            angle = nearest if abs(angle - nearest) < 2.0 else round(angle)
        drag.matrix = rotation(angle, drag.bounds.centre)
        drag.text = tr("{angle} degrees", angle=f"{angle:.0f}")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        drag, self._drag = self._drag, None
        if drag is None:
            return
        self._update_cursor(event.position())
        if drag.kind == "band" and drag.started:
            self._select_band(drag, event.modifiers())
        elif drag.started and drag.kind in ("move", "scale", "rotate"):
            labels = {"move": tr("Move"), "scale": tr("Resize"), "rotate": tr("Rotate")}
            ids = [e.id for e in self._selected()]
            # Keep showing the outlines until the stitches are ready.
            self._outdated = True
            self._session.edit(labels[drag.kind], lambda d: d.transform(ids, drag.matrix))
        self.update()

    def _select_band(self, drag: _Drag, modifiers: Qt.KeyboardModifier) -> None:
        area = QRectF(drag.start, drag.current).normalized()
        low, high = self.to_mm(area.topLeft()), self.to_mm(area.bottomRight())
        found: set[str] = set()
        for element in self._session.document.elements:
            box = element.bounds
            inside = (
                box.min_x >= low[0] and box.max_x <= high[0]
                and box.min_y >= low[1] and box.max_y <= high[1]
            )  # fmt: skip
            if element.visible and inside:
                found.add(element.id)
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            found |= self._session.selection
        self._session.select(found)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._position is not None:
            return
        hit = self.element_at(event.position())
        if hit is None:
            return
        self._drag = None
        group = self._session.document.groups.get(hit.group)
        if group is not None and group.recipe is not None:
            self.edit_requested.emit(group.id)
        else:
            self._session.select([hit.id])

    def leaveEvent(self, event: QEvent) -> None:
        self.hovered.emit(None)

    def _update_cursor(self, position: QPointF) -> None:
        if self._space:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._position is not None:
            self.unsetCursor()
        elif handle := self._handle_at(position):
            self.setCursor(_CURSORS[handle])
        elif self.element_at(position) is not None:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._pan(QPointF(delta.y() + delta.x(), 0) / 2)
        elif delta.y():
            self.zoom(1.0015 ** delta.y(), event.position())
        event.accept()

    def event(self, event: QEvent) -> bool:
        if (
            isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):
            self.zoom(1.0 + event.value(), event.position())
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key, modifiers = event.key(), event.modifiers()
        steps = {
            Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1),
        }  # fmt: skip
        if key == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = True
            self._update_cursor(QPointF(self.mapFromGlobal(QCursor.pos())))
        elif key == Qt.Key.Key_Escape:
            if self._drag is not None:
                self._drag = None
                self.update()
            else:
                self._session.select(())
        elif key in steps and self._session.selection and self._position is None:
            size = 1.0
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                size = 10.0
            elif modifiers & Qt.KeyboardModifier.AltModifier:
                size = 0.1
            dx, dy = (size * v for v in steps[Qt.Key(key)])
            ids = [e.id for e in self._selected()]
            self._session.edit(
                tr("Move"), lambda d: d.transform(ids, translation(dx, dy)), merge="nudge"
            )
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._update_cursor(QPointF(self.mapFromGlobal(QCursor.pos())))
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self._space = False
        super().focusOutEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        if self._fitted:
            self.fit_hoop()
        else:
            self._refresh()

    # Files dropped onto the window ----------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        event.acceptProposedAction()
        self.files_dropped.emit(paths)


def _draw(
    frame: _Frame, first: int, last: int, cancelled: Callable[[], bool] | None = None
) -> bool:
    """Draw some stitches of the scene onto a frame."""
    ratio = frame.image.devicePixelRatio()
    painter = QPainter(frame.image)
    painter.translate(frame.origin)
    painter.scale(frame.scale, frame.scale)
    clip = QRectF(
        -frame.origin.x() / frame.scale,
        -frame.origin.y() / frame.scale,
        frame.image.width() / ratio / frame.scale,
        frame.image.height() / ratio / frame.scale,
    )
    try:
        return paint(
            painter, frame.scene, frame.scale * ratio, frame.options, first, last, clip, cancelled
        )
    finally:
        painter.end()


def _corners(rect: QRectF) -> list[QPointF]:
    return [rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]


def _near(points: np.ndarray, x: float, y: float, reach: float) -> bool:
    """True if a course of stitches passes within ``reach`` of a point."""
    if len(points) < 2:
        return bool(len(points)) and math.hypot(points[0][0] - x, points[0][1] - y) <= reach
    start, delta = points[:-1], np.diff(points, axis=0)
    offset = np.array([x, y]) - start
    length = np.maximum((delta**2).sum(axis=1), 1e-12)
    t = np.clip((offset * delta).sum(axis=1) / length, 0.0, 1.0)[:, None]
    gap = offset - t * delta
    return bool((gap**2).sum(axis=1).min() <= reach**2)
