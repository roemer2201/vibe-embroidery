"""Settings of the selected parts, or of the whole design if nothing is selected."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.elements import (
    CoverStitch,
    Element,
    ShapeElement,
    StitchElement,
    StitchType,
    scaling,
    translation,
)
from vibe_embroidery.core.fabrics import FABRICS
from vibe_embroidery.core.hoops import custom_hoop
from vibe_embroidery.core.threads import Thread
from vibe_embroidery.ui import names
from vibe_embroidery.ui.i18n import tr
from vibe_embroidery.ui.session import Session
from vibe_embroidery.ui.widgets import (
    Choice,
    ColourButton,
    Millimetres,
    OptionalMillimetres,
    ThreadButton,
    hint,
)

_T = StitchType
# Settings that make a difference for each stitch type.
_ROWS = {"row_spacing", "fill_length", "fill_angle"}
_COMMON = {"pull_compensation", "underlay"}
_FIELDS: dict[StitchType, set[str]] = {
    _T.FILL: _ROWS | _COMMON,
    _T.SATIN: {"satin_spacing", "min_width", "max_width"} | _COMMON,
    _T.FILL_SATIN: _ROWS | {"satin_spacing", "line_width"} | _COMMON,
    _T.BORDER: {"satin_spacing", "line_width"} | _COMMON,
    _T.RUN: {"run_length", "run_passes"},
    _T.APPLIQUE: {"cover", "cover_width", "satin_spacing", "trim_in_place"},
}
_OWN_SIZE = "own"


class _Pages(QStackedWidget):
    """Pages that only take the space the visible one needs."""

    def sizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def heightForWidth(self, width: int) -> int:
        page = self.currentWidget()
        return page.heightForWidth(width) if page is not None else super().heightForWidth(width)


class PropertiesPanel(QScrollArea):
    """Switches between the settings of the design and those of the selection."""

    edit_requested = Signal(str)  # id of a group the user wants to edit

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pages = _Pages()
        self.design = DesignPage(session)
        self.selection = SelectionPage(session)
        self.selection.edit_requested.connect(self.edit_requested)
        self._pages.addWidget(self.design)
        self._pages.addWidget(self.selection)
        self.setWidget(self._pages)
        session.document_changed.connect(self._refresh)
        session.selection_changed.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        if self._session.selection:
            self.selection.refresh()
            self._pages.setCurrentWidget(self.selection)
        else:
            self.design.refresh()
            self._pages.setCurrentWidget(self.design)
        self._pages.updateGeometry()
        self._adapt()

    def _adapt(self) -> None:
        """Never let the content be cut off at the right side."""
        widest = max(page.minimumSizeHint().width() for page in (self.design, self.selection))
        self.setMinimumWidth(widest + self.verticalScrollBar().sizeHint().width() + 4)


class DesignPage(QWidget):
    """Name, hoop and fabric."""

    def __init__(self, session: Session) -> None:
        super().__init__()
        self._session = session
        self.name = QLineEdit()
        self.name.editingFinished.connect(self._rename)
        self.hoop = Choice()
        self.hoop.chosen.connect(self._choose_hoop)
        self.fabric = Choice((f.id, tr(f.name)) for f in FABRICS)
        self.fabric.chosen.connect(
            lambda value: session.edit(tr("Fabric"), lambda d: replace(d, fabric_id=str(value)))
        )
        self.background = ColourButton(session.document.background)
        self.background.changed.connect(
            lambda value: session.edit(
                tr("Colour of the fabric"), lambda d: replace(d, background=value)
            )
        )
        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow(tr("Name"), self.name)
        form.addRow(tr("Hoop"), self.hoop)
        form.addRow(tr("Fabric"), self.fabric)
        form.addRow("", hint(tr("The fabric decides about density, underlay and compensation.")))
        form.addRow(tr("Fabric colour"), self.background)

    def refresh(self) -> None:
        document = self._session.document
        self.name.setText(document.name)
        entries = [*names.hoop_entries(document.hoop_id), (_OWN_SIZE, tr("Own size..."))]
        self.hoop.set_entries(entries)
        self.hoop.set_value(document.hoop_id)
        self.fabric.set_value(document.fabric_id)
        self.background.set_colour(document.background)

    def _rename(self) -> None:
        text = self.name.text().strip()
        if text != self._session.document.name:
            self._session.edit(tr("Rename"), lambda d: replace(d, name=text))

    def _choose_hoop(self, value: object) -> None:
        hoop_id = str(value)
        if value == _OWN_SIZE:
            hoop = self._session.document.hoop
            size = ask_size(hoop.width, hoop.height, self)
            if size is None:
                self.refresh()
                return
            hoop_id = custom_hoop(*size).id
        self._session.edit(tr("Hoop"), lambda d: replace(d, hoop_id=hoop_id))


def ask_size(width: float, height: float, parent: QWidget) -> tuple[float, float] | None:
    """Ask for the stitch field of a hoop that is not in the list."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("Own hoop size"))
    fields = Millimetres(10, 1000, width), Millimetres(10, 1000, height)
    form = QFormLayout(dialog)
    form.addRow(tr("Width"), fields[0])
    form.addRow(tr("Height"), fields[1])
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    return (fields[0].value(), fields[1].value()) if dialog.exec() else None


class SelectionPage(QWidget):
    """Thread, stitch type, its parameters, position and size."""

    edit_requested = Signal(str)

    def __init__(self, session: Session) -> None:
        super().__init__()
        self._session = session
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)

        self.edit_button = QPushButton(tr("Edit monogram..."))
        self.edit_button.clicked.connect(self._edit_group)
        layout.addWidget(self.edit_button)

        self.look = QFormLayout()
        self.thread_button = ThreadButton(Thread((0, 0, 0)))
        self.thread_button.changed.connect(
            lambda thread: self._edit(tr("Thread"), lambda e: replace(e, thread=thread))
        )
        self.patch = ColourButton("#d9c7a8")
        self.patch.changed.connect(
            lambda colour: self._edit_shapes(
                tr("Fabric colour"), lambda e: replace(e, patch=colour)
            )
        )
        self.kind = Choice()
        self.kind.chosen.connect(self._choose_kind)
        self.look.addRow(tr("Thread"), self.thread_button)
        self.look.addRow(tr("Stitch type"), self.kind)
        self.look.addRow(tr("Fabric piece"), self.patch)
        layout.addLayout(self.look)

        self._controls = self._make_controls()
        self.parameters = QGroupBox(tr("Stitches"))
        self._form = QFormLayout(self.parameters)
        for name, (label, widget) in self._controls.items():
            self._form.addRow(label, widget)
            widget.setObjectName(name)
        layout.addWidget(self.parameters)

        self.note = hint(
            tr(
                "These stitches come from a file. Resizing changes their density, "
                "so keep it below ten percent."
            )
        )
        layout.addWidget(self.note)
        layout.addWidget(self._make_geometry())
        layout.addStretch()

    # Construction ------------------------------------------------------------------

    def _make_controls(self) -> dict[str, tuple[str, QWidget]]:
        def number(
            name: str, low: float, high: float, step: float, decimals: int, suffix: str = " mm"
        ) -> OptionalMillimetres:
            field = OptionalMillimetres(low, high, step, decimals, suffix)
            field.edited.connect(lambda value: self._set(name, value))
            return field

        def fixed(name: str, low: float, high: float, step: float, decimals: int) -> Millimetres:
            field = Millimetres(low, high, low, step, decimals)
            field.valueChanged.connect(lambda value: self._set(name, round(value, 4)))
            return field

        def choice(name: str, options: dict[Any, str]) -> Choice:
            field = Choice((value, tr(text)) for value, text in options.items())
            field.chosen.connect(lambda value: self._set(name, value))
            return field

        trim = QCheckBox(tr("Stop for cutting the fabric in the hoop"))
        trim.toggled.connect(lambda value: self._set("trim_in_place", value))
        angle = number("fill_angle", 0.0, 179.0, 5.0, 0, suffix=tr(" degrees"))
        angle.setWrapping(False)
        return {
            "cover": (tr("Edge"), choice("cover", names.COVERS)),
            "cover_width": (tr("Edge width"), fixed("cover_width", 1.0, 8.0, 0.5, 1)),
            "trim_in_place": ("", trim),
            "row_spacing": (tr("Row distance"), number("row_spacing", 0.15, 5.0, 0.05, 2)),
            "fill_length": (tr("Stitch length"), number("fill_length", 1.0, 8.0, 0.5, 1)),
            "fill_angle": (tr("Direction"), angle),
            "satin_spacing": (tr("Satin distance"), number("satin_spacing", 0.2, 5.0, 0.05, 2)),
            "line_width": (tr("Satin width"), fixed("line_width", 0.8, 10.0, 0.5, 1)),
            "min_width": (tr("Smallest width"), fixed("min_width", 0.5, 5.0, 0.1, 1)),
            "max_width": (tr("Longest stitch"), fixed("max_width", 3.0, 12.0, 0.5, 1)),
            "run_length": (tr("Stitch length"), fixed("run_length", 0.8, 8.0, 0.1, 1)),
            "run_passes": (tr("Passes"), choice("run_passes", names.PASSES)),
            "pull_compensation": (
                tr("Compensation"),
                number("pull_compensation", 0.0, 1.5, 0.05, 2),
            ),
            "underlay": (tr("Underlay"), choice("underlay", names.UNDERLAYS)),
        }

    def _make_geometry(self) -> QGroupBox:
        box = QGroupBox(tr("Position and size"))
        self.x_field, self.y_field = (Millimetres(-500, 500) for _ in range(2))
        self.width_field, self.height_field = (Millimetres(0.5, 1000) for _ in range(2))
        self.locked = QCheckBox(tr("Keep proportions"))
        self.locked.setChecked(True)
        self.x_field.valueChanged.connect(lambda _: self._move())
        self.y_field.valueChanged.connect(lambda _: self._move())
        self.width_field.valueChanged.connect(lambda _: self._resize(0))
        self.height_field.valueChanged.connect(lambda _: self._resize(1))
        form = QFormLayout(box)
        for text, left, right in (
            (tr("Middle"), self.x_field, self.y_field),
            (tr("Size"), self.width_field, self.height_field),
        ):
            row = QHBoxLayout()
            row.addWidget(left)
            row.addWidget(right)
            form.addRow(text, row)
        form.addRow("", self.locked)
        return box

    # Display -----------------------------------------------------------------------

    def _selected(self) -> list[Element]:
        chosen = self._session.selection
        return [e for e in self._session.document.elements if e.id in chosen]

    def _recipe_group(self) -> str:
        """The group to edit if exactly one with a recipe is selected."""
        groups = {e.group for e in self._selected()}
        if len(groups) != 1:
            return ""
        group = self._session.document.groups.get(next(iter(groups)))
        return group.id if group is not None and group.recipe is not None else ""

    def refresh(self) -> None:
        selected = self._selected()
        if not selected:
            return
        self._updating = True
        self.edit_button.setVisible(bool(self._recipe_group()))
        self.thread_button.used = [e.thread for e in self._session.document.elements]
        self.thread_button.set_thread(selected[0].thread)
        shapes = [e for e in selected if isinstance(e, ShapeElement)]
        self.note.setVisible(any(isinstance(e, StitchElement) for e in selected))
        self._show_shapes(shapes)
        bounds = self._session.document.bounds_of(e.id for e in selected)
        if bounds is not None:
            x, y = bounds.centre
            self.x_field.setValue(x)
            self.y_field.setValue(y)
            self.width_field.setValue(bounds.width)
            self.height_field.setValue(bounds.height)
            self.width_field.setEnabled(bounds.width > 0.1)
            self.height_field.setEnabled(bounds.height > 0.1)
        self._updating = False

    def _show_shapes(self, shapes: list[ShapeElement]) -> None:
        self.parameters.setVisible(bool(shapes))
        self.look.setRowVisible(self.kind, bool(shapes))
        kinds = {s.settings.stitch_type for s in shapes}
        self.look.setRowVisible(self.patch, kinds == {_T.APPLIQUE})
        if not shapes:
            return
        allowed = list(names.STITCH_TYPES)
        if not all(s.is_area for s in shapes):
            allowed = [_T.RUN, _T.SATIN]
        self.kind.set_entries((k, tr(names.STITCH_TYPES[k])) for k in allowed)
        kind = next(iter(kinds)) if len(kinds) == 1 else None
        self.kind.set_value(kind)
        first = shapes[0]
        self.patch.set_colour(first.patch)
        fields = _FIELDS[kind] if kind is not None else set()
        if kind is _T.SATIN and not any(s.is_area for s in shapes):
            fields = (fields | {"line_width"}) - {"min_width"}
        if kind is _T.APPLIQUE and first.settings.cover is not CoverStitch.SATIN:
            fields = fields - {"satin_spacing"}
        self.parameters.setVisible(bool(fields))
        for name, (_, widget) in self._controls.items():
            self._form.setRowVisible(widget, name in fields)
            value = getattr(first.settings, name)
            if isinstance(widget, OptionalMillimetres):
                widget.set_optional(value)
            elif isinstance(widget, Millimetres):
                widget.setValue(value)
            elif isinstance(widget, Choice):
                widget.set_value(value)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)

    # Changes -----------------------------------------------------------------------

    def _edit(self, label: str, change: Callable[[Element], Element], merge: str = "") -> None:
        if not self._updating:
            ids = self._session.selection
            self._session.edit(label, lambda d: d.update(ids, change), merge)

    def _edit_shapes(
        self, label: str, change: Callable[[ShapeElement], ShapeElement], merge: str = ""
    ) -> None:
        def apply(element: Element) -> Element:
            return change(element) if isinstance(element, ShapeElement) else element

        self._edit(label, apply, merge)

    def _set(self, name: str, value: Any) -> None:
        self._edit_shapes(
            tr("Stitch settings"),
            lambda e: replace(e, settings=replace(e.settings, **{name: value})),
            merge=f"setting:{name}",
        )

    def _choose_kind(self, value: object) -> None:
        assert isinstance(value, StitchType)
        self._set("stitch_type", value)

    def _edit_group(self) -> None:
        group = self._recipe_group()
        if group:
            self.edit_requested.emit(group)

    def _move(self) -> None:
        bounds = self._session.document.bounds_of(self._session.selection)
        if self._updating or bounds is None:
            return
        x, y = bounds.centre
        matrix = translation(self.x_field.value() - x, self.y_field.value() - y)
        ids = self._session.selection
        self._session.edit(tr("Move"), lambda d: d.transform(ids, matrix), merge="position")

    def _resize(self, axis: int) -> None:
        bounds = self._session.document.bounds_of(self._session.selection)
        if self._updating or bounds is None:
            return
        old = (bounds.width, bounds.height)
        new = (self.width_field.value(), self.height_field.value())
        factors = [1.0, 1.0]
        factors[axis] = new[axis] / old[axis]
        if self.locked.isChecked():
            factors[1 - axis] = factors[axis]
        matrix = scaling(factors[0], factors[1], bounds.centre)
        ids = self._session.selection
        self._session.edit(tr("Resize"), lambda d: d.transform(ids, matrix), merge="size")
