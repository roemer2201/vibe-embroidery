"""Convert a picture into embroidery or appliques, with a live preview."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import CoverStitch, Element
from vibe_embroidery.core.threads import RGB, Thread, nearest_thread
from vibe_embroidery.imaging.graphics import (
    Choice as ColourChoice,
)
from vibe_embroidery.imaging.graphics import (
    ColourArea,
    GraphicOptions,
    Tracing,
    Use,
    build_elements,
    suits_applique,
    trace_graphic,
)
from vibe_embroidery.imaging.lineart import (
    LineOptions,
    LineStyle,
    LineTracing,
    build_line_elements,
    looks_like_drawing,
    trace_lines,
)
from vibe_embroidery.imaging.loader import Picture, crop_margins, load_picture
from vibe_embroidery.imaging.segment import MAX_COLOURS
from vibe_embroidery.ui import names
from vibe_embroidery.ui.i18n import tr
from vibe_embroidery.ui.icons import swatch
from vibe_embroidery.ui.info import summary
from vibe_embroidery.ui.preview import PictureView, StitchPreview, picture_image
from vibe_embroidery.ui.renderer import shape_path
from vibe_embroidery.ui.widgets import Choice, Millimetres, OptionColumn, ThreadButton, hint
from vibe_embroidery.ui.worker import Worker

log = logging.getLogger(__name__)

_LARGEST = 120.0  # proposed size of the longer side, mm
_DELAY = 350  # milliseconds without changes until the picture is separated again


@dataclass
class _Row:
    """Controls for one colour of the picture."""

    area: ColourArea
    use: Choice
    thread_button: ThreadButton


class ImageDialog(QDialog):
    """Everything that has to be decided to turn a picture into stitches.

    After ``exec`` returns true, ``elements`` holds the result.
    """

    def __init__(self, path: Path, document: Document, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Convert picture: {name}", name=path.name))
        self._original = load_picture(path)
        log.info("picture %s: %d x %d pixels", path, self._original.width, self._original.height)
        self._cropped = crop_margins(self._original)
        self._tracing: Tracing | LineTracing | None = None
        self._rows: list[_Row] = []
        self._decided: dict[tuple[RGB, Use], ColourChoice] = {}
        self.elements: list[Element] = []
        self.name = path.stem

        self._tracer = Worker("tracing", self)
        self._tracer.finished.connect(self._traced)
        self._tracer.failed.connect(self._trace_failed)
        self._timer = QTimer(self, interval=_DELAY, singleShot=True)
        self._timer.timeout.connect(self._trace)
        self._build_timer = QTimer(self, interval=60, singleShot=True)
        self._build_timer.timeout.connect(self._build)

        self._make_views(document)
        self._make_options(document)
        self._make_layout()
        self._show_mode()
        self._trace()
        self.resize(1120, 740)

    # Construction -----------------------------------------------------------------

    def _make_views(self, document: Document) -> None:
        self.preview = StitchPreview(document)
        self.preview.changed.connect(self._preview_changed)
        self.picture_view = PictureView()
        self.colour_view = PictureView()
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.views = QStackedWidget()
        for text, view in (
            (tr("Stitches"), self.preview),
            (tr("Colours"), self.colour_view),
            (tr("Picture"), self.picture_view),
        ):
            self.tabs.addTab(text)
            self.views.addWidget(view)
        self.tabs.currentChanged.connect(self.views.setCurrentIndex)
        self.figures = QLabel()

    def _make_options(self, document: Document) -> None:
        self.mode_areas = QRadioButton(tr("Areas: logo, clip art, graphic"))
        self.mode_lines = QRadioButton(tr("Lines: line drawing"))
        drawing = looks_like_drawing(self._cropped)
        (self.mode_lines if drawing else self.mode_areas).setChecked(True)
        self.kind_embroidery = QRadioButton(tr("Embroider everything"))
        self.kind_applique = QRadioButton(tr("Applique: large areas from fabric"))
        self.kind_embroidery.setChecked(True)
        self._groups = QButtonGroup(self), QButtonGroup(self)
        for group, buttons in zip(
            self._groups,
            ((self.mode_areas, self.mode_lines), (self.kind_embroidery, self.kind_applique)),
            strict=True,
        ):
            for button in buttons:
                group.addButton(button)
        self.mode_lines.toggled.connect(self._mode_changed)
        self.kind_applique.toggled.connect(self._kind_changed)

        self.crop = QCheckBox(tr("Ignore empty margins"))
        self.crop.setChecked(True)
        hoop = document.hoop
        width, height = self._picture().width, self._picture().height
        fitting = min((hoop.width - 10) / width, (hoop.height - 10) / height)
        scale = min(fitting, _LARGEST / max(width, height))
        self.width_field = Millimetres(5, 1000, width * scale)
        self.height_field = Millimetres(5, 1000, height * scale)
        self.width_field.valueChanged.connect(lambda _: self._resized(True))
        self.height_field.valueChanged.connect(lambda _: self._resized(False))
        self.crop.toggled.connect(self._crop_changed)
        self._show_picture()

        self.colours = QSpinBox()
        self.colours.setRange(1, MAX_COLOURS)
        self.colours.setSpecialValueText(tr("Automatic"))
        self.colours.setValue(1)
        self.smoothing = Choice(
            [(0, tr("None")), (1, tr("Light")), (2, tr("Medium")), (3, tr("Strong"))]
        )
        self.smoothing.set_value(1)
        self.min_area = Millimetres(0.2, 100, 1.5, 0.5, 1, tr(" mm2"))
        self.colours.valueChanged.connect(self._later)
        self.smoothing.chosen.connect(self._later)
        self.min_area.valueChanged.connect(self._later)

        self.cover = Choice((c, tr(text)) for c, text in names.COVERS.items())
        self.cover.set_value(CoverStitch.SATIN)
        self.cover_width = Millimetres(1.5, 8, 3.5, 0.5)
        self.trim = QCheckBox(tr("Stop for cutting the fabric in the hoop"))
        self.trim.setChecked(True)
        self.cover.chosen.connect(self._soon)
        self.cover_width.valueChanged.connect(self._soon)
        self.trim.toggled.connect(self._soon)

        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(-50, 50)
        self.threshold.valueChanged.connect(self._later)
        self.invert = QCheckBox(tr("Light lines on a dark background"))
        self.invert.toggled.connect(self._later)
        self.line_style = Choice((s, tr(text)) for s, text in names.LINE_STYLES.items())
        self.line_style.set_value(LineStyle.RUN)
        self.line_style.chosen.connect(self._line_style_changed)
        self.passes = Choice((n, tr(text)) for n, text in names.PASSES.items())
        self.passes.set_value(2)
        self.passes.chosen.connect(self._soon)
        self.line_width = Millimetres(0.8, 8, 1.5, 0.1)
        self.line_width.valueChanged.connect(self._soon)
        self.line_thread = ThreadButton(nearest_thread((0, 0, 0)))
        self.line_thread.changed.connect(self._line_thread_chosen)
        self._line_thread_fixed = False

    def _make_layout(self) -> None:
        options = QWidget()
        column = QVBoxLayout(options)
        column.setContentsMargins(4, 0, 10, 0)

        kind = QGroupBox(tr("Kind of picture"))
        rows = QVBoxLayout(kind)
        rows.addWidget(self.mode_areas)
        rows.addWidget(self.mode_lines)
        column.addWidget(kind)

        size = QGroupBox(tr("Size"))
        form = QFormLayout(size)
        both = QHBoxLayout()
        both.addWidget(self.width_field)
        both.addWidget(QLabel("x"))
        both.addWidget(self.height_field)
        form.addRow(tr("Width x height"), both)
        form.addRow("", self.crop)
        column.addWidget(size)

        self.result_box = QGroupBox(tr("Result"))
        rows = QVBoxLayout(self.result_box)
        rows.addWidget(self.kind_embroidery)
        rows.addWidget(self.kind_applique)
        column.addWidget(self.result_box)

        self.colour_box = QGroupBox(tr("Colours"))
        colour_layout = QVBoxLayout(self.colour_box)
        form = QFormLayout()
        form.addRow(tr("Number"), self.colours)
        form.addRow(tr("Smoothing"), self.smoothing)
        form.addRow(tr("Smallest area"), self.min_area)
        colour_layout.addLayout(form)
        self.table = QGridLayout()
        self.table.setColumnStretch(3, 1)
        colour_layout.addLayout(self.table)
        column.addWidget(self.colour_box)

        self.applique_box = QGroupBox(tr("Appliques"))
        form = QFormLayout(self.applique_box)
        form.addRow(tr("Edge"), self.cover)
        form.addRow(tr("Edge width"), self.cover_width)
        form.addRow("", self.trim)
        column.addWidget(self.applique_box)

        self.line_box = QGroupBox(tr("Lines"))
        self._line_form = QFormLayout(self.line_box)
        self._line_form.addRow(tr("Fewer or more lines"), self.threshold)
        self._line_form.addRow("", self.invert)
        self._line_form.addRow(tr("Stitch type"), self.line_style)
        self._line_form.addRow(tr("Passes"), self.passes)
        self._line_form.addRow(tr("Satin width"), self.line_width)
        self._line_form.addRow(tr("Thread"), self.line_thread)
        column.addWidget(self.line_box)
        column.addWidget(hint(tr("Afterwards every part can still be changed in the main window.")))
        column.addStretch()

        left = QVBoxLayout()
        left.addWidget(self.tabs)
        left.addWidget(self.views, 1)
        left.addWidget(self.figures)
        body = QHBoxLayout()
        body.addLayout(left, 1)
        body.addWidget(OptionColumn(options, 430))
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(tr("Insert"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(self.buttons)

    # Reactions --------------------------------------------------------------------

    def _picture(self) -> Picture:
        return self._cropped if self.crop.isChecked() else self._original

    def _show_picture(self) -> None:
        self.picture_view.set_image(picture_image(self._picture()))

    def _later(self) -> None:
        """Separate the picture again after a short pause."""
        self._timer.start()
        self._preview_changed()

    def _soon(self) -> None:
        """Only the stitches change."""
        self._build_timer.start()
        self._preview_changed()

    def _show_mode(self) -> None:
        lines = self.mode_lines.isChecked()
        applique = any(row.use.value is Use.APPLIQUE for row in self._rows)
        self.result_box.setVisible(not lines)
        self.colour_box.setVisible(not lines)
        self.applique_box.setVisible(not lines and applique)
        self.line_box.setVisible(lines)
        style = self.line_style.value
        self._line_form.setRowVisible(self.passes, style is LineStyle.RUN)
        self._line_form.setRowVisible(self.line_width, style is LineStyle.SATIN)

    def _mode_changed(self) -> None:
        self._tracing = None
        self._show_mode()
        self._trace()

    def _kind_changed(self) -> None:
        self._decided.clear()
        for row in self._rows:
            row.use.set_value(self._proposal(row.area))
        self._show_mode()
        self._show_colours()
        self._soon()

    def _line_style_changed(self) -> None:
        self._show_mode()
        self._soon()

    def _line_thread_chosen(self) -> None:
        self._line_thread_fixed = True
        self._show_colours()
        self._soon()

    def _resized(self, by_width: bool) -> None:
        picture = self._picture()
        ratio = picture.height / picture.width
        with QSignalBlocker(self.width_field), QSignalBlocker(self.height_field):
            if by_width:
                self.height_field.setValue(self.width_field.value() * ratio)
            else:
                self.width_field.setValue(self.height_field.value() / ratio)
        self._later()

    def _crop_changed(self) -> None:
        self._show_picture()
        self._resized(True)

    # Separating the picture ---------------------------------------------------------

    def _trace(self) -> None:
        self._timer.stop()
        picture, width = self._picture(), self.width_field.value()
        job: Callable[[Callable[[], bool]], object]
        if self.mode_lines.isChecked():
            options = self._line_options()
            log.debug("tracing lines, %.1f mm: %s", width, options)
            job = lambda _: trace_lines(picture, width, options)  # noqa: E731
        else:
            colours = self.colours.value() if self.colours.value() > 1 else 0
            smoothing = self.smoothing.value
            assert isinstance(smoothing, int)
            smallest = self.min_area.value()
            log.debug(
                "tracing areas, %.1f mm: %d colours, smoothing %d, smallest %.1f mm2",
                width, colours, smoothing, smallest,
            )  # fmt: skip
            job = lambda _: trace_graphic(  # noqa: E731
                picture, width, colours, smoothing, smallest
            )
        self._tracer.start(job)
        self._preview_changed()

    def _traced(self, tracing: Tracing | LineTracing) -> None:
        self._tracing = tracing
        if isinstance(tracing, Tracing):
            self._fill_table(tracing)
        elif not self._line_thread_fixed:
            self.line_thread.set_thread(tracing.thread)
        self._show_mode()
        self._show_colours()
        self._build()

    def _trace_failed(self, message: str) -> None:
        self._tracing = None
        self._build_timer.stop()
        self.colour_view.set_image(QImage())
        self.preview.clear_with_error(message)

    def _proposal(self, area: ColourArea) -> Use:
        if area.use is Use.SKIP:
            return Use.SKIP
        if self.kind_applique.isChecked() and suits_applique(area.geometry):
            return Use.APPLIQUE
        return Use.EMBROIDER

    def _fill_table(self, tracing: Tracing) -> None:
        """One row per colour. Decisions stay valid for colours that did not change."""
        while (item := self.table.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows = []
        whole = tracing.width * tracing.height
        for number, area in enumerate(tracing.areas):
            # The paper and an enclosed detail can have exactly the same RGB.
            decided = self._decided.get((area.rgb, area.use))
            use = Choice((u, tr(text)) for u, text in names.USES.items())
            use.set_value(decided.use if decided else self._proposal(area))
            button = ThreadButton(decided.thread if decided else area.thread)
            use.chosen.connect(self._decide)
            button.changed.connect(self._decide)
            colour = QLabel()
            colour.setPixmap(swatch("#{:02x}{:02x}{:02x}".format(*area.rgb), 22).pixmap(22, 22))
            share = QLabel(f"{100.0 * area.geometry.area / whole:.0f} %")
            share.setProperty("role", "hint")
            for column, widget in enumerate((colour, share, use, button)):
                self.table.addWidget(widget, number, column)
            self._rows.append(_Row(area, use, button))

    def _decide(self) -> None:
        """The user changed a row."""
        self._decided = {(row.area.rgb, row.area.use): self._choice(row) for row in self._rows}
        self._show_mode()
        self._show_colours()
        self._soon()

    @staticmethod
    def _choice(row: _Row) -> ColourChoice:
        use = row.use.value
        assert isinstance(use, Use)
        return ColourChoice(use, row.thread_button.thread_colour)

    def _show_colours(self) -> None:
        """Draw the areas in the colours of their threads or fabrics."""
        tracing = self._tracing
        if tracing is None:
            return
        scale = 1100.0 / max(tracing.width, tracing.height)
        image = QImage(
            max(1, round(tracing.width * scale)),
            max(1, round(tracing.height * scale)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(scale, scale)
        painter.translate(tracing.width / 2, tracing.height / 2)
        if isinstance(tracing, LineTracing):
            painter.fillPath(shape_path(tracing.ink), QColor(self.line_thread.thread_colour.hex))
        else:
            for row in self._rows:
                choice = self._choice(row)
                if choice.use is not Use.SKIP:
                    colour = choice.thread.rgb
                    if choice.use is Use.APPLIQUE:
                        colour = row.area.rgb
                    painter.fillPath(shape_path(row.area.geometry), QColor(*colour))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(0, 0, 1, 1))
        painter.end()
        self.colour_view.set_image(image)

    # Stitches -------------------------------------------------------------------------

    def _line_options(self) -> LineOptions:
        style, passes = self.line_style.value, self.passes.value
        assert isinstance(style, LineStyle)
        assert isinstance(passes, int)
        return LineOptions(
            threshold=self.threshold.value(),
            invert=self.invert.isChecked(),
            style=style,
            passes=passes,
            line_width=self.line_width.value(),
        )

    def _build(self) -> None:
        self._build_timer.stop()
        tracing = self._tracing
        if tracing is None:
            return
        if isinstance(tracing, LineTracing):
            thread: Thread = self.line_thread.thread_colour
            options = self._line_options()
            self.preview.show_elements(lambda: build_line_elements(tracing, thread, options))
            return
        choices = [self._choice(row) for row in self._rows]
        cover = self.cover.value
        assert isinstance(cover, CoverStitch)
        graphic = GraphicOptions(
            cover=cover,
            cover_width=self.cover_width.value(),
            trim_in_place=self.trim.isChecked(),
        )
        self.preview.show_elements(lambda: build_elements(tracing, choices, graphic))

    @property
    def busy(self) -> bool:
        return (
            self._timer.isActive()
            or self._build_timer.isActive()
            or self._tracer.busy
            or not (self.preview.ready or self.preview.error)
        )

    def _preview_changed(self) -> None:
        result = self.preview.result
        filled = result is not None and len(result.plan) > 0
        self.ok_button.setEnabled(not self.busy and self.preview.ready and filled)
        if self.busy:
            self.figures.setText(tr("Computing stitches..."))
        elif self.preview.error:
            self.figures.setText(self.preview.error)
        elif result is not None and filled:
            self.figures.setText(summary(result.plan.stats))
        else:
            self.figures.setText(tr("Nothing to sew with these settings."))

    def accept(self) -> None:
        if self.preview.result is not None and self.ok_button.isEnabled():
            self.elements = list(self.preview.result.elements)
            super().accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        self._build_timer.stop()
        self._tracer.stop()
        self.preview.stop()
        super().done(result)
