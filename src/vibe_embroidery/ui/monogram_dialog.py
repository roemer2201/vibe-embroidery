"""Create or change a monogram, with a live preview."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import Element
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.lettering.fonts import FontInfo, bundled_fonts, find_font, system_fonts
from vibe_embroidery.lettering.frames import FrameShape
from vibe_embroidery.lettering.monogram import (
    THREE_LETTERS,
    FrameStyle,
    Layout,
    LetterStyle,
    MonogramSpec,
    build_monogram,
)
from vibe_embroidery.ui import names
from vibe_embroidery.ui.i18n import tr
from vibe_embroidery.ui.info import summary
from vibe_embroidery.ui.preview import StitchPreview
from vibe_embroidery.ui.widgets import (
    Choice,
    ColourButton,
    Millimetres,
    OptionColumn,
    ThreadButton,
    hint,
)

_THREADS = 3  # number of buttons for separate letter colours
_SHORT = (*THREE_LETTERS, Layout.OVERLAP)


def _qt_font(info: FontInfo, size: int = 15) -> QFont | None:
    """A Qt font for showing the name of a font in its own style."""
    if info.bundled:
        number = QFontDatabase.addApplicationFont(info.path)
        families = QFontDatabase.applicationFontFamilies(number) if number >= 0 else []
        if not families:
            return None
        font = QFont(families[0], size)
        if "bold" in info.style.lower():
            font.setWeight(
                QFont.Weight.DemiBold if "semi" in info.style.lower() else QFont.Weight.Bold
            )
        return font
    if info.family in QFontDatabase.families():
        return QFontDatabase.font(info.family, info.style, size)
    return None


class MonogramDialog(QDialog):
    """Asks for text, font, layout, stitches and frame.

    After ``exec`` returns true, ``spec`` and ``elements`` hold the result.
    """

    def __init__(
        self, spec: MonogramSpec, document: Document, new: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Create monogram") if new else tr("Edit monogram"))
        self.spec = spec
        self.elements: list[Element] = []
        self._updating = False
        self._timer = QTimer(self, interval=120, singleShot=True)
        self._timer.timeout.connect(self._build)
        self.preview = StitchPreview(document)
        self.preview.changed.connect(self._preview_changed)
        self.figures = QLabel()
        self._make_fields(spec)
        self._make_layout(new)
        self._show(spec)
        self._build()
        self.resize(1080, 720)

    # Construction ------------------------------------------------------------------

    def _make_fields(self, spec: MonogramSpec) -> None:
        self.text = QLineEdit()
        self.text.setMaxLength(60)
        self.text.textChanged.connect(self._changed)
        self.layout_choice = Choice((v, tr(text)) for v, text in names.LAYOUTS.items())
        self.font_choice = Choice()
        self.system = QCheckBox(tr("Also show the fonts of this computer"))
        self.size_field = Millimetres(3, 360, 50)
        self.spacing = Millimetres(-30, 100, 0, 1, 0, " %")
        self.radius = Millimetres(10, 500, 60, 5)
        self.below = QCheckBox(tr("Along the lower side of the circle"))
        self.style_choice = Choice((v, tr(text)) for v, text in names.LETTER_STYLES.items())
        self.thread_buttons = [ThreadButton(spec.threads[0]) for _ in range(_THREADS)]
        self.separate = QCheckBox(tr("Letters in different colours"))
        self.patch = ColourButton(spec.patch)
        self.frame = Choice((v, tr(text)) for v, text in names.FRAMES.items())
        self.frame_style = Choice((v, tr(text)) for v, text in names.FRAME_STYLES.items())
        self.frame_width = Millimetres(1, 8, 2, 0.5)
        self.frame_padding = Millimetres(1, 60, 5, 1)
        self.frame_thread = ThreadButton(spec.frame_thread)

        external = spec.font and not any(f.key == spec.font for f in bundled_fonts())
        self.system.setChecked(bool(external))
        self._fill_fonts()
        self.system.toggled.connect(self._fill_fonts)
        self.system.toggled.connect(self._changed)
        for choice in (self.layout_choice, self.style_choice, self.frame, self.frame_style):
            choice.chosen.connect(self._changed)
        self.font_choice.chosen.connect(self._changed)
        for field in (self.size_field, self.spacing, self.radius):
            field.valueChanged.connect(self._changed)
        for field in (self.frame_width, self.frame_padding):
            field.valueChanged.connect(self._changed)
        for box in (self.below, self.separate):
            box.toggled.connect(self._changed)
        for button in (*self.thread_buttons, self.frame_thread):
            button.changed.connect(self._changed)
        self.patch.changed.connect(self._changed)

    def _fill_fonts(self) -> None:
        current = self.font_choice.value or self.spec.font
        fonts: list[FontInfo] = list(bundled_fonts())
        if self.system.isChecked():
            known = {f.key for f in fonts}
            QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                fonts += [f for f in system_fonts() if f.key not in known]
            finally:
                QGuiApplication.restoreOverrideCursor()
        self.font_choice.set_entries((f.key, f.label) for f in fonts)
        for row, info in enumerate(fonts):
            font = _qt_font(info)
            if font is not None:
                self.font_choice.setItemData(row, font, 6)  # Qt.FontRole
        self.font_choice.set_value(current)
        if self.font_choice.currentIndex() < 0:
            self.font_choice.setCurrentIndex(0)

    def _make_layout(self, new: bool) -> None:
        options = QWidget()
        column = QVBoxLayout(options)
        column.setContentsMargins(4, 0, 10, 0)

        letters = QGroupBox(tr("Letters"))
        self._letter_form = form = QFormLayout(letters)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow(tr("Text"), self.text)
        form.addRow(tr("Arrangement"), self.layout_choice)
        form.addRow(tr("Font"), self.font_choice)
        form.addRow("", self.system)
        form.addRow(tr("Letter height"), self.size_field)
        form.addRow(tr("Letter spacing"), self.spacing)
        form.addRow(tr("Radius"), self.radius)
        form.addRow("", self.below)
        self._order_hint = hint(
            tr("Enter the letters from left to right. The surname is traditionally in the middle.")
        )
        form.addRow("", self._order_hint)
        column.addWidget(letters)

        look = QGroupBox(tr("Stitches"))
        self._look_form = form = QFormLayout(look)
        form.addRow(tr("Stitch type"), self.style_choice)
        form.addRow(tr("Thread"), self.thread_buttons[0])
        form.addRow("", self.separate)
        form.addRow("", self.thread_buttons[1])
        form.addRow("", self.thread_buttons[2])
        form.addRow(tr("Fabric piece"), self.patch)
        column.addWidget(look)

        frame = QGroupBox(tr("Frame"))
        self._frame_form = form = QFormLayout(frame)
        form.addRow(tr("Shape"), self.frame)
        form.addRow(tr("Stitch type"), self.frame_style)
        form.addRow(tr("Line width"), self.frame_width)
        form.addRow(tr("Distance"), self.frame_padding)
        form.addRow(tr("Thread"), self.frame_thread)
        column.addWidget(frame)
        column.addStretch()

        left = QVBoxLayout()
        left.addWidget(self.preview, 1)
        left.addWidget(self.figures)
        body = QHBoxLayout()
        body.addLayout(left, 1)
        body.addWidget(OptionColumn(options))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(tr("Insert") if new else tr("Apply"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)

    # Values --------------------------------------------------------------------------

    def _show(self, spec: MonogramSpec) -> None:
        self._updating = True
        self.text.setText(spec.text)
        self.layout_choice.set_value(spec.layout)
        if spec.font:
            self.font_choice.set_value(spec.font)
        self.size_field.setValue(spec.size)
        self.spacing.setValue(100.0 * spec.letter_spacing)
        self.radius.setValue(spec.arc_radius)
        self.below.setChecked(spec.arc_below)
        self.style_choice.set_value(spec.style)
        self.separate.setChecked(len(spec.threads) > 1)
        for number, button in enumerate(self.thread_buttons):
            button.set_thread(spec.threads[min(number, len(spec.threads) - 1)])
        self.patch.set_colour(spec.patch)
        self.frame.set_value(spec.frame)
        self.frame_style.set_value(spec.frame_style)
        self.frame_width.setValue(spec.frame_width)
        self.frame_padding.setValue(spec.frame_padding)
        self.frame_thread.set_thread(spec.frame_thread)
        self._updating = False
        self._show_rows()

    def _read(self) -> MonogramSpec:
        layout, style = self.layout_choice.value, self.style_choice.value
        frame, frame_style = self.frame.value, self.frame_style.value
        assert isinstance(layout, Layout)
        assert isinstance(style, LetterStyle)
        assert isinstance(frame, FrameShape)
        assert isinstance(frame_style, FrameStyle)
        threads = [b.thread_colour for b in self.thread_buttons]
        return replace(
            self.spec,
            text=self.text.text(),
            layout=layout,
            font=str(self.font_choice.value or ""),
            size=self.size_field.value(),
            letter_spacing=self.spacing.value() / 100.0,
            arc_radius=self.radius.value(),
            arc_below=self.below.isChecked(),
            style=style,
            threads=tuple(threads) if self.separate.isChecked() else (threads[0],),
            patch=self.patch.colour,
            frame=frame,
            frame_style=frame_style,
            frame_width=self.frame_width.value(),
            frame_padding=self.frame_padding.value(),
            frame_thread=self.frame_thread.thread_colour,
        )

    def _show_rows(self) -> None:
        """Only show fields that make a difference."""
        layout = self.layout_choice.value
        arc = layout is Layout.ARC
        self._letter_form.setRowVisible(self.radius, arc)
        self._letter_form.setRowVisible(self.below, arc)
        self._letter_form.setRowVisible(self._order_hint, layout in THREE_LETTERS)
        separate = self.separate.isChecked()
        for button in self.thread_buttons[1:]:
            self._look_form.setRowVisible(button, separate)
        self._look_form.setRowVisible(self.patch, self.style_choice.value is LetterStyle.APPLIQUE)
        framed = self.frame.value is not FrameShape.NONE
        satin = self.frame_style.value is FrameStyle.SATIN
        leaves = self.frame.value is FrameShape.WREATH
        for widget, visible in (
            (self.frame_style, framed and not leaves),
            (self.frame_width, framed and satin and not leaves),
            (self.frame_padding, framed),
            (self.frame_thread, framed),
        ):
            self._frame_form.setRowVisible(widget, visible)
        height = tr("Total height") if layout in _SHORT else tr("Letter height")
        self._letter_form.labelForField(self.size_field).setText(height)  # type: ignore[attr-defined]

    # Preview ------------------------------------------------------------------------------

    def _changed(self) -> None:
        if self._updating:
            return
        self._show_rows()
        self._timer.start()
        self._preview_changed()

    def _build(self) -> None:
        self._timer.stop()
        self.spec = spec = self._read()
        self.preview.show_elements(lambda: build_monogram(spec))

    @property
    def busy(self) -> bool:
        return self._timer.isActive() or not (self.preview.ready or self.preview.error)

    def _preview_changed(self) -> None:
        result = self.preview.result
        self.ok_button.setEnabled(not self.busy and self.preview.ready)
        if self.busy:
            self.figures.setText(tr("Computing stitches..."))
        elif result is not None and self.preview.ready:
            self.figures.setText(summary(result.plan.stats))
        else:
            self.figures.clear()

    def accept(self) -> None:
        if self.preview.result is not None and self.ok_button.isEnabled():
            self.elements = list(self.preview.result.elements)
            super().accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        self.preview.stop()
        super().done(result)


def current_spec(spec: MonogramSpec, members: Sequence[Element]) -> MonogramSpec:
    """The specification with the threads the parts have now.

    Colours can also be changed in the main window. Editing must not bring back old ones.
    """
    letters = [e.thread for e in members if e.name != "Frame"]
    frame = [e.thread for e in members if e.name == "Frame"]
    if letters:
        same = all(t.same_colour(letters[0]) for t in letters)
        spec = replace(spec, threads=(letters[0],) if same else tuple(letters[:_THREADS]))
    if frame:
        spec = replace(spec, frame_thread=frame[0])
    return spec


def default_spec(document: Document) -> MonogramSpec:
    """A pleasant starting point that fits into the hoop."""
    blue = next(t for t in janome_chart() if t.code == "207")
    font = next((f.key for f in bundled_fonts() if f.family == "Playfair Display"), "")
    size = min(50.0, 0.45 * min(document.hoop.width, document.hoop.height))
    return MonogramSpec(
        "ABC", Layout.CLASSIC, font if find_font(font) else "", size,
        threads=(blue,), frame=FrameShape.CIRCLE, frame_thread=blue,
    )  # fmt: skip
