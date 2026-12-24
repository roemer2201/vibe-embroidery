"""Draw stitch plans.

Threads are drawn as thick lines with a darker edge and a highlight. The brightness
depends on the direction, because real embroidery thread shines differently depending on
how the light falls on it. That is what makes the parts of a design stand out.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QTransform
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import ShapeElement
from vibe_embroidery.core.stitchplan import KIND_JUMP, KIND_STITCH, Role, StitchPlan

THREAD_WIDTH = 0.38  # millimetres
_LIGHT = math.radians(35.0)
_TURN = math.radians(14.0)  # a new shade begins when the direction changes this much
_LONGEST_BATCH = 1500


@dataclass(frozen=True)
class RenderOptions:
    realistic: bool = True
    show_jumps: bool = False
    show_points: bool = False


@dataclass
class _Batch:
    """Consecutive stitches in one colour and shade."""

    first: int  # number of the first stitch
    lines: list[QLineF]
    edge: QColor
    body: QColor
    shine: QColor


@dataclass
class Scene:
    """A stitch plan prepared for drawing."""

    batches: list[_Batch] = field(default_factory=list)
    starts: list[int] = field(default_factory=list)  # first stitch of every batch
    boxes: np.ndarray = field(default_factory=lambda: np.zeros((0, 4)))  # and its bounds
    jumps: list[tuple[int, QLineF]] = field(default_factory=list)
    points: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    patches: list[tuple[int, QPainterPath, QColor]] = field(default_factory=list)
    count: int = 0


def shape_path(geometry: BaseGeometry) -> QPainterPath:
    """Outline of an area or course of lines as a path."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for part in getattr(geometry, "geoms", [geometry]):
        if isinstance(part, Polygon):
            rings = [part.exterior, *part.interiors]
        else:
            rings = [part]
        for ring in rings:
            points = np.asarray(ring.coords)[:, :2]
            if len(points) < 2:
                continue
            path.moveTo(*points[0].tolist())
            for x, y in points[1:].tolist():
                path.lineTo(x, y)
    return path


def prepare(plan: StitchPlan, document: Document | None = None) -> Scene:
    """Convert a plan to lines, grouped by colour and shade."""
    flat = plan.flat
    scene = Scene(points=flat.xy, count=len(flat))
    if len(flat) < 2:
        return scene
    if document is not None:
        scene.patches = _patches(plan, document)
    start, end = flat.xy[:-1], flat.xy[1:]
    delta = end - start
    angle = np.arctan2(delta[:, 1], delta[:, 0]).tolist()
    kind = flat.kind[1:].tolist()
    block = flat.block[1:].tolist()
    rows = np.hstack([start, end]).tolist()
    colours = [b.thread.rgb for b in plan.colour_blocks]

    lines: list[QLineF] = []
    first, reference, current = 0, 0.0, -1
    for i, (x1, y1, x2, y2) in enumerate(rows):
        if kind[i] != KIND_STITCH:
            if lines:
                scene.batches.append(_batch(first, lines, colours[current], reference))
                lines = []
            if kind[i] == KIND_JUMP:
                scene.jumps.append((i + 1, QLineF(x1, y1, x2, y2)))
            continue
        turn = abs((angle[i] - reference + math.pi / 2) % math.pi - math.pi / 2)
        if lines and (turn > _TURN or block[i] != current or len(lines) >= _LONGEST_BATCH):
            scene.batches.append(_batch(first, lines, colours[current], reference))
            lines = []
        if not lines:
            first, reference, current = i + 1, angle[i], block[i]
        lines.append(QLineF(x1, y1, x2, y2))
    if lines:
        scene.batches.append(_batch(first, lines, colours[current], reference))
    if scene.batches:
        scene.starts = [b.first for b in scene.batches]
        index = np.array(scene.starts) - 1
        low = np.minimum.reduceat(np.minimum(start, end), index)
        high = np.maximum.reduceat(np.maximum(start, end), index)
        scene.boxes = np.hstack([low - THREAD_WIDTH, high + THREAD_WIDTH])
    return scene


def _patches(plan: StitchPlan, document: Document) -> list[tuple[int, QPainterPath, QColor]]:
    """Fabric pieces and the stitch before which they appear."""
    appliques = {
        e.id: e for e in document.elements if isinstance(e, ShapeElement) and e.is_applique
    }
    result = []
    position = 0
    for step in plan:
        element = appliques.get(step.element_id)
        if element is not None and step.role is not Role.PLACEMENT:
            del appliques[step.element_id]
            result.append((position, shape_path(element.geometry), QColor(element.patch)))
        position += len(step.run)
    return result


def _batch(first: int, lines: list[QLineF], rgb: tuple[int, int, int], angle: float) -> _Batch:
    shade = 0.80 + 0.26 * abs(math.sin(angle - _LIGHT))
    r, g, b = (min(255.0, 14.0 + c * shade) for c in rgb)
    body = QColor(round(r), round(g), round(b))
    edge = QColor(round(r * 0.58), round(g * 0.58), round(b * 0.58))
    lift = 0.30 + 0.22 * abs(math.sin(angle - _LIGHT))
    shine = QColor(*(round(c + (255.0 - c) * lift) for c in (r, g, b)))
    return _Batch(first, lines, edge, body, shine)


def _pen(colour: QColor, width: float, round_ends: bool) -> QPen:
    cap = Qt.PenCapStyle.RoundCap if round_ends else Qt.PenCapStyle.FlatCap
    return QPen(QBrush(colour), width, Qt.PenStyle.SolidLine, cap)


def paint(
    painter: QPainter,
    scene: Scene,
    scale: float,
    options: RenderOptions,
    first: int = 0,
    last: int | None = None,
    clip: QRectF | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> bool:
    """Draw the stitches ``first`` to ``last``; the painter uses millimetres.

    ``scale`` is the number of pixels per millimetre and decides about details. Stitches
    outside of ``clip`` may be left out. Returns False if the drawing was cancelled.
    """
    last = scene.count if last is None else last
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    thickness = THREAD_WIDTH * scale
    patches = [p for p in scene.patches if first <= p[0] < last]
    begin_batch = max(0, bisect.bisect_right(scene.starts, first) - 1)
    end_batch = bisect.bisect_left(scene.starts, last)
    visible = _visible(scene, clip)
    for number in range(begin_batch, end_batch):
        batch = scene.batches[number]
        begin = batch.first
        while patches and patches[0][0] <= begin:
            _paint_patch(painter, *patches.pop(0)[1:])
        if begin + len(batch.lines) <= first or not visible[number]:
            continue
        if cancelled is not None and number % 16 == 0 and cancelled():
            return False
        lines = batch.lines[max(0, first - begin) : last - begin]
        if not options.realistic:
            painter.setPen(_pen(batch.body, 1.2 / scale, False))
            painter.drawLines(lines)
        elif thickness < 1.1:
            painter.setPen(_pen(batch.body, max(THREAD_WIDTH, 0.9 / scale), False))
            painter.drawLines(lines)
        else:
            detailed = thickness > 2.6
            painter.setPen(_pen(batch.edge, THREAD_WIDTH, detailed))
            painter.drawLines(lines)
            painter.setPen(_pen(batch.body, 0.74 * THREAD_WIDTH, detailed))
            painter.drawLines(lines)
            if detailed:
                painter.setPen(_pen(batch.shine, 0.24 * THREAD_WIDTH, False))
                painter.drawLines(lines)
    for _, path, colour in patches:
        _paint_patch(painter, path, colour)
    if options.show_jumps:
        painter.setPen(QPen(QColor(200, 40, 160), 1.2 / scale, Qt.PenStyle.DashLine))
        painter.drawLines([line for number, line in scene.jumps if first <= number < last])
    if options.show_points and scale > 2.0:
        painter.setPen(_pen(QColor(20, 20, 20), 2.6 / scale, True))
        shown = scene.points[first:last]
        painter.drawPoints([QPointF(x, y) for x, y in shown.tolist()])
    return True


def _visible(scene: Scene, clip: QRectF | None) -> list[bool]:
    if clip is None or not len(scene.boxes):
        return [True] * len(scene.batches)
    low_x, low_y, high_x, high_y = scene.boxes.T
    mask = (
        (low_x < clip.right()) & (high_x > clip.left())
        & (low_y < clip.bottom()) & (high_y > clip.top())
    )  # fmt: skip
    return [bool(v) for v in mask.tolist()]


def _paint_patch(painter: QPainter, path: QPainterPath, colour: QColor) -> None:
    painter.fillPath(path, colour)
    weave = QColor(colour.darker(112))
    brush = QBrush(weave, Qt.BrushStyle.Dense7Pattern)
    brush.setTransform(painter.worldTransform().inverted()[0])
    painter.fillPath(path, brush)


def render_image(
    plan: StitchPlan,
    document: Document | None = None,
    scale: float = 8.0,
    margin: float = 3.0,
    background: str | None = None,
    options: RenderOptions | None = None,
    largest: int = 6000,
) -> QImage:
    """A picture of the design. Without ``background`` it is transparent."""
    bounds = plan.bounds
    width, height = bounds.width + 2 * margin, bounds.height + 2 * margin
    scale = min(scale, largest / max(width, height))
    size = QSize(max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale)))
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(background) if background else Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setTransform(
        QTransform(scale, 0, 0, scale, (margin - bounds.min_x) * scale,
                   (margin - bounds.min_y) * scale)
    )  # fmt: skip
    paint(painter, prepare(plan, document), scale, options or RenderOptions())
    painter.end()
    return image


def fit_rect(
    content: QRectF, view: QSize, margin: float, max_scale: float = math.inf
) -> tuple[float, QPointF]:
    """Scale and offset that show ``content`` centred in a view."""
    width, height = max(content.width(), 1.0), max(content.height(), 1.0)
    scale = min((view.width() - 2 * margin) / width, (view.height() - 2 * margin) / height)
    scale = min(max_scale, max(scale, 0.05))
    centre = content.center()
    offset = QPointF(view.width() / 2 - centre.x() * scale, view.height() / 2 - centre.y() * scale)
    return scale, offset
