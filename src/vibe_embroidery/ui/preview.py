"""Previews for dialogs: stitches computed in the background, and plain pictures."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import numpy as np
import shapely
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QWidget

from vibe_embroidery.core.document import DEFAULT_BACKGROUND, Document
from vibe_embroidery.core.elements import Element, ShapeElement
from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.digitize.planner import Cancelled, Planner
from vibe_embroidery.imaging.loader import Picture
from vibe_embroidery.ui import theme
from vibe_embroidery.ui.i18n import tr
from vibe_embroidery.ui.renderer import RenderOptions, Scene, fit_rect, paint, prepare
from vibe_embroidery.ui.worker import Worker

_MARGIN = 18.0


@dataclass(frozen=True, eq=False)
class Result:
    """What a preview shows."""

    elements: tuple[Element, ...]
    plan: StitchPlan
    scene: Scene
    image: QImage


class StitchPreview(QWidget):
    """Shows elements as they will be sewn.

    Creating the elements and computing their stitches happens in the background.
    Elements that stay the same keep their stitches from one request to the next.
    """

    changed = Signal()  # there is a new result, an error, or work has begun

    def __init__(self, document: Document, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._document = replace(document, elements=(), groups={})
        self.planner = Planner()
        self.result: Result | None = None
        self.error = ""
        self._worker = Worker("preview", self)
        self._worker.finished.connect(self._arrived)
        self._worker.failed.connect(self._failed)
        self._redraw = Worker("preview-image", self)
        self._redraw.finished.connect(self._redrawn)
        self.setMinimumSize(420, 380)

    @property
    def ready(self) -> bool:
        """True if the result belongs to the latest request and can be used."""
        return not self._worker.busy and not self.error and self.result is not None

    def show_elements(self, build: Callable[[], Sequence[Element]]) -> None:
        """Compute new content. ``build`` runs in the background and may raise errors."""
        size, ratio = self.size(), self.devicePixelRatioF()
        known = self.result.elements if self.result is not None else ()

        def job(obsolete: Callable[[], bool]) -> Result:
            elements = _keep_ids(known, build())
            if obsolete():
                raise Cancelled
            document = self._document.add(elements)
            plan = self.planner.plan(document, cancelled=obsolete)
            scene = prepare(plan, document)
            image = _render(scene, plan, size, ratio, obsolete)
            return Result(tuple(elements), plan, scene, image)

        self.error = ""
        self._worker.start(job)
        self.update()
        self.changed.emit()

    def stop(self) -> None:
        self._worker.stop()
        self._redraw.stop()

    def clear_with_error(self, message: str) -> None:
        """Invalidate the last preview if preparing its replacement failed."""
        self._worker.cancel()
        self._redraw.cancel()
        self.result = None
        self._failed(message)

    def _arrived(self, result: Result) -> None:
        self.result = result
        if result.image.size() != self._pixels():
            self._request_image()
        self.update()
        self.changed.emit()

    def _failed(self, message: str) -> None:
        self.error = message
        self.update()
        self.changed.emit()

    def _pixels(self) -> QSize:
        ratio = self.devicePixelRatioF()
        return QSize(round(self.width() * ratio), round(self.height() * ratio))

    def _request_image(self) -> None:
        result = self.result
        if result is None:
            return
        size, ratio = self.size(), self.devicePixelRatioF()
        self._redraw.start(
            lambda obsolete: (result, _render(result.scene, result.plan, size, ratio, obsolete))
        )

    def _redrawn(self, drawn: tuple[Result, QImage]) -> None:
        if drawn[0] is self.result:
            self.result = replace(drawn[0], image=drawn[1])
            self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._request_image()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._document.background or DEFAULT_BACKGROUND))
        if self.result is not None and not self.error:
            painter.setOpacity(0.45 if self._worker.busy else 1.0)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF(self.rect()), self.result.image)
            painter.setOpacity(1.0)
        text = self.error or (tr("Computing stitches...") if self._worker.busy else "")
        if text:
            _message(painter, QRectF(self.rect()), text, bool(self.error))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(theme.colour("border"), 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


def _render(
    scene: Scene, plan: StitchPlan, size: QSize, ratio: float, obsolete: Callable[[], bool]
) -> QImage:
    image = QImage(
        max(1, round(size.width() * ratio)),
        max(1, round(size.height() * ratio)),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.fill(Qt.GlobalColor.transparent)
    bounds = plan.bounds
    area = QRectF(bounds.min_x, bounds.min_y, bounds.width, bounds.height)
    scale, offset = fit_rect(area, size, _MARGIN)
    painter = QPainter(image)
    painter.scale(ratio, ratio)
    painter.translate(offset)
    painter.scale(scale, scale)
    finished = paint(painter, scene, scale * ratio, RenderOptions(), cancelled=obsolete)
    painter.end()
    if not finished:
        raise Cancelled
    return image


def _message(painter: QPainter, area: QRectF, text: str, serious: bool) -> None:
    flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
    room = area.adjusted(30, 30, -30, -30)
    box = painter.boundingRect(room, flags, text).adjusted(-14, -9, 14, 9)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(150, 40, 45, 235) if serious else QColor(32, 36, 42, 215))
    painter.drawRoundedRect(box, 6, 6)
    painter.setPen(QColor(255, 255, 255))
    painter.drawText(box, flags, text)


def _keep_ids(known: Sequence[Element], elements: Sequence[Element]) -> list[Element]:
    """Give shapes that existed before their old ids, so that their stitches are reused."""
    ids: dict[tuple[object, ...], list[str]] = {}
    for old in known:
        if isinstance(old, ShapeElement):
            ids.setdefault(_likeness(old), []).append(old.id)
    result: list[Element] = []
    for new in elements:
        same = ids.get(_likeness(new)) if isinstance(new, ShapeElement) else None
        result.append(replace(new, id=same.pop(0)) if same else new)
    return result


def _likeness(element: ShapeElement) -> tuple[object, ...]:
    """Equal for shapes that differ at most in position and colour."""
    geometry = element.geometry
    count = int(shapely.get_num_coordinates(geometry))
    return element.settings, count, round(geometry.area, 3), round(geometry.length, 3)


class PictureView(QWidget):
    """A picture, scaled to the available space."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self.setMinimumSize(420, 380)

    def set_image(self, image: QImage) -> None:
        self._image = image
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(255, 255, 255))
        painter.fillRect(self.rect(), QBrush(QColor(226, 228, 232), Qt.BrushStyle.Dense6Pattern))
        if not self._image.isNull():
            size = self._image.size()
            size.scale(
                self.size() - QSize(int(2 * _MARGIN), int(2 * _MARGIN)),
                Qt.AspectRatioMode.KeepAspectRatio,
            )
            corner = QPointF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF(corner, size.toSizeF()), self._image)
        painter.setPen(QPen(theme.colour("border"), 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


def picture_image(picture: Picture) -> QImage:
    """Convert a picture for display, reduced to screen size."""
    pixels = np.ascontiguousarray(picture.pixels)
    image = QImage(
        pixels.tobytes(), picture.width, picture.height, 4 * picture.width,
        QImage.Format.Format_RGBA8888,
    ).copy()  # fmt: skip
    if max(image.width(), image.height()) > 1600:
        image = image.scaled(
            1600, 1600, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )  # fmt: skip
    return image
