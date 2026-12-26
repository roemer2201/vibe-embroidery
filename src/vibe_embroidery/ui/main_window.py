"""The main window: menus, tool bar and the panels around the drawing area."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import shapely
from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery import APP_NAME, __version__
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document, Group, document_from_plan
from vibe_embroidery.core.elements import (
    Element,
    ShapeElement,
    new_id,
    scaling,
    translation,
)
from vibe_embroidery.core.files import safe_name
from vibe_embroidery.core.hoops import smallest_hoop
from vibe_embroidery.core.project_io import EXTENSION, ProjectError, load_project, save_project
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats import READABLE, FormatError, read_design
from vibe_embroidery.imaging.loader import EXTENSIONS as PICTURES
from vibe_embroidery.imaging.loader import PictureError
from vibe_embroidery.lettering.monogram import is_monogram, spec_from_recipe, spec_to_recipe
from vibe_embroidery.ui.browser import BrowserDialog
from vibe_embroidery.ui.canvas import Canvas
from vibe_embroidery.ui.export_dialog import ExportDialog
from vibe_embroidery.ui.i18n import error_text, number, tr
from vibe_embroidery.ui.icons import icon
from vibe_embroidery.ui.image_dialog import ImageDialog
from vibe_embroidery.ui.info import InfoPanel, summary
from vibe_embroidery.ui.log_dialog import LogDialog
from vibe_embroidery.ui.monogram_dialog import MonogramDialog, current_spec, default_spec
from vibe_embroidery.ui.objects import ObjectPanel
from vibe_embroidery.ui.properties import PropertiesPanel
from vibe_embroidery.ui.renderer import render_image
from vibe_embroidery.ui.session import Session
from vibe_embroidery.ui.settings_dialog import SettingsDialog
from vibe_embroidery.ui.simulation import SimulationBar
from vibe_embroidery.ui.theme import apply_theme
from vibe_embroidery.ui.widgets import heading, hint, show_warning
from vibe_embroidery.ui.worksheet import WorksheetDialog, applique_pieces, save_template

log = logging.getLogger(__name__)


def pattern(extensions: Sequence[str]) -> str:
    """File dialog filter for both spellings, because Linux distinguishes them."""
    return " ".join(f"*{e} *{e.upper()}" for e in extensions)


class MainWindow(QMainWindow):
    """Connects the panels with the session and offers all commands."""

    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self.session = Session(self._empty_document(), self)
        self.canvas = Canvas(self.session)
        self.simulation = SimulationBar()
        self._make_actions()
        self._make_layout()
        self._make_menus()
        self._make_tool_bar()
        self._make_status_bar()
        self._connect()
        self.setMinimumSize(900, 600)
        self._restore_window()
        self._refresh()

    def _empty_document(self) -> Document:
        return Document(hoop_id=self.config.hoop_id, fabric_id=self.config.fabric_id)

    # Construction -----------------------------------------------------------------

    def _action(
        self,
        name: str,
        text: str,
        handler: Callable[[], object],
        shortcut: QKeySequence.StandardKey | str | None = None,
        symbol: str = "",
        tip: str = "",
    ) -> QAction:
        action = QAction(text, self)
        action.setObjectName(name)
        if symbol:
            action.setIcon(icon(symbol))
            self._symbols[name] = symbol
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        plain = text.replace("&", "").rstrip(".")
        key = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        action.setToolTip((tip or plain) + (f" ({key})" if key else ""))
        action.triggered.connect(lambda _=False: self._run(name, handler))
        self.actions_by_name[name] = action
        return action

    def _run(self, name: str, handler: Callable[[], object]) -> None:
        log.debug("command %s", name)
        handler()

    def _toggle(
        self, name: str, text: str, checked: bool, handler: Callable[[bool], object], symbol: str
    ) -> QAction:
        action = QAction(icon(symbol), text, self)
        action.setObjectName(name)
        action.setCheckable(True)
        self._symbols[name] = symbol
        action.setChecked(checked)
        action.toggled.connect(lambda value: log.debug("command %s: %s", name, value))
        action.toggled.connect(handler)
        self.actions_by_name[name] = action
        return action

    def _make_actions(self) -> None:
        self.actions_by_name: dict[str, QAction] = {}
        self._symbols: dict[str, str] = {}
        keys = QKeySequence.StandardKey
        self._action("new", tr("&New"), self.new, keys.New, "new")
        self._action("open", tr("&Open..."), self.open, keys.Open, "open")
        self._action("save", tr("&Save"), self.save, keys.Save, "save")
        self._action("save_as", tr("Save &as..."), self.save_as, "Ctrl+Shift+S")
        self._action(
            "picture", tr("&Picture..."), self.convert_picture, "Ctrl+P", "image",
            tr("Convert a picture into embroidery or appliques"),
        )  # fmt: skip
        self._action(
            "monogram", tr("&Monogram or text..."), self.create_monogram, "Ctrl+M", "monogram"
        )
        self._action(
            "insert", tr("Embroidery &file..."), self.insert, None, "open",
            tr("Add the content of an embroidery file to this design"),
        )  # fmt: skip
        self._action(
            "export", tr("Save for the &machine..."), self.export, "Ctrl+Shift+E", "export",
            tr("Write a JEF or DST file for the embroidery machine"),
        )  # fmt: skip
        self._action("export_picture", tr("Save as p&icture..."), self.export_picture)
        self._action(
            "worksheet", tr("&Worksheet..."), self.show_worksheet, "Ctrl+Shift+P", "worksheet",
            tr("Colour sequence and instructions for printing"),
        )  # fmt: skip
        self._action(
            "template", tr("&Cutting template..."), self.export_template, None, "cut",
            tr("Outlines of all fabric pieces in original size"),
        )  # fmt: skip
        self._action(
            "browse", tr("Overview of a &folder..."), self.browse, "Ctrl+Shift+O", "zoom_fit",
            tr("Shows all embroidery files of a folder"),
        )  # fmt: skip
        self._action("settings", tr("&Settings..."), self.show_settings, None, "settings")
        self._action("quit", tr("&Quit"), self.close, "Ctrl+Q")
        self._action("undo", tr("&Undo"), self.session.undo, keys.Undo, "undo")
        self._action("redo", tr("&Redo"), self.session.redo, "Ctrl+Shift+Z", "redo")
        self._action("select_all", tr("Select &all"), self.select_all, keys.SelectAll)
        self._action("duplicate", tr("Dupl&icate"), self.duplicate, "Ctrl+D", "duplicate")
        self._action("delete", tr("&Delete"), self.delete, keys.Delete, "delete")
        self._action(
            "split", tr("Split into &parts"), self.split, None, "split",
            tr("Turn separate areas into parts that can be changed one by one"),
        )  # fmt: skip
        self._action("earlier", tr("Sew &earlier"), lambda: self.move_in_order(-1), "Ctrl+Up", "up")
        self._action("later", tr("Sew &later"), lambda: self.move_in_order(1), "Ctrl+Down", "down")
        self._action(
            "rotate_left", tr("Rotate le&ft"), lambda: self.rotate(-90), "Ctrl+L", "rotate_left",
            tr("Turn by 90 degrees to the left, everything if nothing is selected"),
        )  # fmt: skip
        self._action(
            "rotate_right", tr("Rotate ri&ght"), lambda: self.rotate(90), "Ctrl+R", "rotate_right",
            tr("Turn by 90 degrees to the right, everything if nothing is selected"),
        )  # fmt: skip
        self._action(
            "flip_h", tr("Mirror &horizontally"), lambda: self.mirror(-1, 1), None, "flip_h"
        )
        self._action("flip_v", tr("Mirror &vertically"), lambda: self.mirror(1, -1), None, "flip_v")
        self._action("centre", tr("&Centre in the hoop"), self.centre, "Ctrl+E", "centre")
        self._action("zoom_in", tr("Zoom &in"), lambda: self.canvas.zoom(1.25), "Ctrl++", "zoom_in")
        self._action(
            "zoom_out", tr("Zoom &out"), lambda: self.canvas.zoom(0.8), "Ctrl+-", "zoom_out"
        )
        self._action("fit_hoop", tr("Show the &hoop"), self.canvas.fit_hoop, "Ctrl+0", "hoop")
        self._action(
            "fit_design", tr("Show the &design"), self.canvas.fit_design, "Ctrl+9", "zoom_fit"
        )
        self._toggle("realistic", tr("&Realistic threads"), True, self._set_realistic, "thread")
        self._toggle("jumps", tr("&Jump threads"), False, self._set_jumps, "jumps")
        self._toggle("points", tr("Needle &points"), False, self._set_points, "points")
        self._toggle("grid", tr("&Grid, 10 mm"), True, self.canvas.set_grid, "grid")
        self._action("play", tr("Play the &simulation"), self.simulation.toggle, "F5", "play")
        self._action("help", tr("&Keyboard and mouse..."), self.show_help, "F1", "help")
        self._action(
            "log", tr("Show the &log..."), self.show_log, None, "log",
            tr("What the application did and which errors occurred"),
        )  # fmt: skip
        self._action("about", tr("&About..."), self.about, None, "info")

    def _make_layout(self) -> None:
        centre = QWidget()
        layout = QVBoxLayout(centre)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.simulation)
        self.setCentralWidget(centre)
        self.welcome = Welcome(self.canvas)
        self.welcome.open_requested.clicked.connect(self.open)
        self.welcome.picture_requested.clicked.connect(self.convert_picture)
        self.welcome.monogram_requested.clicked.connect(self.create_monogram)

        buttons = [
            self.actions_by_name[n] for n in ("earlier", "later", "split", "duplicate", "delete")
        ]
        self.objects = ObjectPanel(self.session, buttons)
        self.properties = PropertiesPanel(self.session)
        self.info = InfoPanel(self.session)
        left, right = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
        self._dock("objects", tr("Sewing order"), self.objects, left)
        self._dock("properties", tr("Properties"), self.properties, right)
        self._dock("info", tr("Information"), self.info, right)
        self.resizeDocks(
            [self.docks["objects"], self.docks["properties"]], [270, 300], Qt.Orientation.Horizontal
        )
        self.resizeDocks(
            [self.docks["properties"], self.docks["info"]], [460, 400], Qt.Orientation.Vertical
        )

    def _dock(self, name: str, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> None:
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        if not hasattr(self, "docks"):
            self.docks: dict[str, QDockWidget] = {}
        self.docks[name] = dock

    def _make_menus(self) -> None:
        act = self.actions_by_name
        bar = self.menuBar()
        self.file_menu = bar.addMenu(tr("&File"))
        self.file_menu.addActions([act["new"], act["open"]])
        self.recent_menu = self.file_menu.addMenu(tr("Open &recent"))
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self.file_menu.addAction(act["browse"])
        self.file_menu.addSeparator()
        self.file_menu.addActions([act["save"], act["save_as"]])
        self.file_menu.addSeparator()
        exports = ("export", "worksheet", "template", "export_picture")
        self.file_menu.addActions([act[n] for n in exports])
        self.file_menu.addSeparator()
        self.file_menu.addAction(act["quit"])

        edit = bar.addMenu(tr("&Edit"))
        edit.addActions([act["undo"], act["redo"]])
        edit.addSeparator()
        edit.addActions([act[n] for n in ("select_all", "duplicate", "delete", "split")])
        edit.addSeparator()
        edit.addActions([act[n] for n in ("earlier", "later")])
        edit.addSeparator()
        arrange = ("rotate_left", "rotate_right", "flip_h", "flip_v", "centre")
        edit.addActions([act[n] for n in arrange])

        self.insert_menu = bar.addMenu(tr("&Insert"))
        self.insert_menu.addActions([act[n] for n in ("picture", "monogram", "insert")])

        view = bar.addMenu(tr("&View"))
        view.addActions([act[n] for n in ("fit_hoop", "fit_design", "zoom_in", "zoom_out")])
        view.addSeparator()
        view.addActions([act[n] for n in ("realistic", "jumps", "points", "grid")])
        view.addSeparator()
        for dock in self.docks.values():
            view.addAction(dock.toggleViewAction())
        view.addSeparator()
        view.addAction(act["play"])

        self.extras_menu = bar.addMenu(tr("E&xtras"))
        self.extras_menu.addAction(act["settings"])
        self.help_menu = bar.addMenu(tr("&Help"))
        self.help_menu.addActions([act["help"], act["log"], act["about"]])

        self.canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self._context_menu)
        tree = self.objects.list
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(
            lambda point: self._context_menu(point, tree.viewport())
        )

    def _context_menu(self, point: object, widget: QWidget | None = None) -> None:
        menu = QMenu(self)
        act = self.actions_by_name
        if self.session.selection:
            menu.addActions([act[n] for n in ("duplicate", "delete", "split")])
            menu.addSeparator()
            menu.addActions([act[n] for n in ("earlier", "later")])
            menu.addSeparator()
            menu.addActions(
                [act[n] for n in ("rotate_left", "rotate_right", "flip_h", "flip_v", "centre")]
            )
        else:
            menu.addActions([act[n] for n in ("select_all", "rotate_left", "rotate_right")])
            menu.addSeparator()
            menu.addActions([act[n] for n in ("fit_hoop", "fit_design")])
        menu.exec((widget or self.canvas).mapToGlobal(point))  # type: ignore[call-overload]

    def _make_tool_bar(self) -> None:
        act = self.actions_by_name
        bar = QToolBar(tr("Tool bar"))
        bar.setObjectName("tools")
        bar.setMovable(False)
        bar.setIconSize(QSize(22, 22))
        bar.addActions([act["new"], act["open"], act["save"]])
        bar.addSeparator()
        self._labelled: list[QToolButton] = []
        for name, text in (("picture", tr("Picture")), ("monogram", tr("Monogram"))):
            button = QToolButton()
            button.setDefaultAction(act[name])
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setText(text)
            bar.addWidget(button)
            self._labelled.append(button)
        bar.addSeparator()
        bar.addActions([act["undo"], act["redo"]])
        bar.addSeparator()
        # Buttons of their own, because hiding a command would hide it in the menus as well.
        self._spare: list[QAction] = []
        for name in ("rotate_left", "rotate_right"):
            button = QToolButton()
            button.setDefaultAction(act[name])
            button.setIconSize(bar.iconSize())
            self._spare.append(bar.addWidget(button))
        self._spare.append(bar.addSeparator())
        bar.addActions([act[n] for n in ("fit_hoop", "fit_design", "zoom_out", "zoom_in")])
        bar.addSeparator()
        bar.addActions([act[n] for n in ("realistic", "jumps", "points", "grid")])
        room = QWidget()
        room.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(room)
        bar.addAction(act["worksheet"])
        export = QToolButton()
        export.setDefaultAction(act["export"])
        export.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        export.setText(tr("For the machine"))
        export.setProperty("role", "main")
        export.setIcon(icon("export", "#ffffff"))
        bar.addWidget(export)
        self.tool_bar = bar
        self.addToolBar(bar)

    def _make_status_bar(self) -> None:
        bar = self.statusBar()
        self._summary = QLabel()
        self._place = QLabel()
        self._place.setMinimumWidth(
            self._place.fontMetrics().horizontalAdvance("-000,0 / -000,0 mm ")
        )
        self._busy = QLabel(tr("Computing stitches..."))
        self._busy.hide()
        bar.addWidget(self._summary)
        bar.addPermanentWidget(self._busy)
        bar.addPermanentWidget(self._place)

    def _connect(self) -> None:
        session = self.session
        session.document_changed.connect(self._refresh)
        session.selection_changed.connect(self._refresh)
        session.history_changed.connect(self._refresh)
        session.plan_changed.connect(self._plan_changed)
        session.busy_changed.connect(self._busy.setVisible)
        session.failed.connect(
            lambda text: self.show_error(tr("The stitches could not be computed."), text)
        )
        self.simulation.position_changed.connect(self.canvas.set_position)
        self.canvas.hovered.connect(self._show_place)
        self.canvas.files_dropped.connect(self.open_files)
        self.canvas.edit_requested.connect(self.edit_monogram)
        self.properties.edit_requested.connect(self.edit_monogram)
        self.info.place_chosen.connect(self._show_position)

    # Display ----------------------------------------------------------------------

    def _refresh(self) -> None:
        session, act = self.session, self.actions_by_name
        name = session.document.name or tr("Untitled")
        self.setWindowTitle(f"{name}[*] - {APP_NAME}")
        self.setWindowModified(session.modified)
        for action, label, text in (
            ("undo", session.undo_label, tr("&Undo")),
            ("redo", session.redo_label, tr("&Redo")),
        ):
            act[action].setEnabled(label is not None)
            act[action].setText(f"{text}: {label}" if label else text)
        selected = bool(session.selection)
        for action in ("duplicate", "delete", "earlier", "later", "flip_h", "flip_v"):
            act[action].setEnabled(selected)
        act["split"].setEnabled(any(_parts(e) > 1 for e in self.selected()))
        empty = not session.document.elements
        for action in ("select_all", "rotate_left", "rotate_right", "centre"):
            act[action].setEnabled(not empty)
        self.welcome.setVisible(empty)
        self._refresh_exports()

    def _refresh_exports(self) -> None:
        """Exporting needs stitches that belong to the current design."""
        session = self.session
        ready = len(session.plan) > 0 and session.planned is session.document
        for name in ("export", "worksheet", "export_picture"):
            self.actions_by_name[name].setEnabled(ready)
        self.actions_by_name["template"].setEnabled(bool(applique_pieces(session.document)))

    def _plan_changed(self) -> None:
        self._refresh_exports()
        self.simulation.set_plan(self.session.plan)
        stats = self.session.plan.stats
        self._summary.setText(summary(stats) if stats.stitches else "")

    def _show_place(self, place: tuple[float, float] | None) -> None:
        self._place.setText("" if place is None else f"{number(place[0])} / {number(place[1])} mm")

    def _show_position(self, x: float, y: float) -> None:
        self.canvas.show_place(x, y)

    def _set_realistic(self, value: bool) -> None:
        self.canvas.set_options(replace(self.canvas.options, realistic=value))

    def _set_jumps(self, value: bool) -> None:
        self.canvas.set_options(replace(self.canvas.options, show_jumps=value))

    def _set_points(self, value: bool) -> None:
        self.canvas.set_options(replace(self.canvas.options, show_points=value))

    def show_error(self, text: str, details: str = "") -> None:
        show_warning(self, f"{text}\n\n{details}" if details else text)

    def _cannot_open(self, path: Path, error: Exception) -> None:
        self.show_error(tr("The file {name} cannot be opened.", name=path.name), error_text(error))

    # Files -----------------------------------------------------------------------------

    def _start_directory(self) -> str:
        return self.config.last_directory or str(Path.home())

    def _proposal(self, ending: str) -> Path:
        """Where to save something that belongs to the open design."""
        name = safe_name(self.session.document.name, tr("Untitled"))
        return Path(self._start_directory()) / f"{name}{ending}"

    def remember(self, path: Path, recent: bool = True) -> None:
        """Keep directory and file for next time."""
        self.config.last_directory = str(path.parent)
        if recent:
            self.config.add_recent(path)
        self._save_config()

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError:
            log.exception("cannot save the settings")

    def confirm_discard(self) -> bool:
        """Offer to save changes. False means that the user wants to stay."""
        # Choosing a hoop for the first design is nothing worth keeping.
        untouched = self.session.path is None and not self.session.document.elements
        if untouched or not self.session.modified:
            return True
        button = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self,
            APP_NAME,
            tr("Save the changes to this design?"),
            button.Save | button.Discard | button.Cancel,
            button.Save,
        )
        if answer == button.Save:
            return self.save()
        return bool(answer == button.Discard)

    def new(self) -> None:
        if self.confirm_discard():
            self.session.open(self._empty_document())
            self.canvas.fit_hoop()

    def open(self) -> None:
        filters = [
            f"{tr('All supported files')} ({pattern([EXTENSION, *READABLE, *PICTURES])})",
            f"{tr('Embroidery files')} ({pattern(READABLE)})",
            f"{tr('Projects')} ({pattern([EXTENSION])})",
            f"{tr('Pictures')} ({pattern(PICTURES)})",
        ]
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Open"), self._start_directory(), ";;".join(filters)
        )
        if path:
            self.open_file(Path(path))

    def open_files(self, paths: Sequence[str]) -> None:
        """Files were dropped onto the window."""
        for index, path in enumerate(paths):
            # Pictures are always added to the open design.
            if index == 0 and Path(path).suffix.lower() not in PICTURES:
                if not self.open_file(Path(path)):
                    return  # do not insert the other files into the previous design
            else:
                self.insert_file(Path(path))

    def open_file(self, path: Path) -> bool:
        """Open a project, an embroidery file or a picture."""
        extension = path.suffix.lower()
        if extension in PICTURES:
            return self.insert_file(path)
        if not self.confirm_discard():
            return False
        try:
            if extension == EXTENSION:
                document = load_project(path)
                self.session.open(document, path)
            else:
                self.session.open(self._read(path))
        except (OSError, FormatError, ProjectError) as error:
            self._cannot_open(path, error)
            return False
        log.info("opened %s: %d parts", path, len(self.session.document.elements))
        self.canvas.fit_hoop()
        self.remember(path)
        return True

    def _read(self, path: Path) -> Document:
        """An embroidery file as a document in a hoop that is large enough."""
        design = read_design(path)
        # A file header may include personal text, for instance the name of a monogram.
        log.debug(
            "read %s: %s, hoop code %s, %d stitches",
            path,
            design.info.format,
            design.info.hoop_code,
            sum(len(step.run) for step in design.plan),
        )
        document = document_from_plan(design.plan, path.stem)
        document = replace(document, hoop_id=self.config.hoop_id, fabric_id=self.config.fabric_id)
        return with_fitting_hoop(document)

    def insert(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Insert embroidery file"),
            self._start_directory(),
            f"{tr('Embroidery files')} ({pattern([*READABLE, EXTENSION])})",
        )
        if path:
            self.insert_file(Path(path))

    def insert_file(self, path: Path) -> bool:
        """Add a file to the open design."""
        if path.suffix.lower() in PICTURES:
            return self._convert(path)
        try:
            document = load_project(path) if path.suffix.lower() == EXTENSION else self._read(path)
        except (OSError, FormatError, ProjectError) as error:
            self._cannot_open(path, error)
            return False
        merged, added = self.session.document.merged(document)
        if not merged.name:
            merged = replace(merged, name=document.name or path.stem)
        if len(merged.elements) == len(added):
            merged = with_fitting_hoop(merged)
        self.session.change(tr("Insert file"), merged, added)
        self.canvas.setFocus()
        self.remember(path)
        return True

    def convert_picture(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Convert picture"),
            self._start_directory(),
            f"{tr('Pictures')} ({pattern(PICTURES)})",
        )
        if path:
            self._convert(Path(path))

    def _convert(self, path: Path) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            dialog = ImageDialog(path, self.session.document, self)
        except (OSError, PictureError) as error:
            QApplication.restoreOverrideCursor()
            self._cannot_open(path, error)
            return False
        QApplication.restoreOverrideCursor()
        self.remember(path, recent=False)
        accepted = bool(dialog.exec())
        if accepted:
            planner = dialog.preview.planner
            self.add_elements(dialog.elements, dialog.name, tr("Convert picture"), planner=planner)
        dialog.deleteLater()
        return accepted

    def create_monogram(self) -> None:
        dialog = MonogramDialog(
            default_spec(self.session.document), self.session.document, True, self
        )
        if dialog.exec():
            self.add_elements(
                dialog.elements,
                dialog.spec.text.strip(),
                tr("Create monogram"),
                spec_to_recipe(dialog.spec),
                dialog.preview.planner,
            )
        dialog.deleteLater()

    def edit_monogram(self, group_id: str) -> None:
        document = self.session.document
        group = document.groups.get(group_id)
        if group is None or not is_monogram(group.recipe):
            return
        assert group.recipe is not None
        try:
            spec = spec_from_recipe(group.recipe)
        except (KeyError, TypeError, ValueError) as error:
            self.show_error(tr("The monogram cannot be edited."), str(error))
            return
        spec = current_spec(spec, document.group_members(group_id))
        dialog = MonogramDialog(spec, document, False, self)
        if dialog.exec():
            elements = [e.transformed(group.matrix) for e in dialog.elements]
            name = group.name
            if name == spec.text.strip():  # keep names that the user has chosen
                name = dialog.spec.text.strip()
            changed = replace(group, name=name, recipe=spec_to_recipe(dialog.spec))
            self.session.change(
                tr("Edit monogram"),
                document.replace_group(changed, elements),
                [e.id for e in elements],
                planner=dialog.preview.planner,
            )
        dialog.deleteLater()

    def add_elements(
        self,
        elements: Sequence[Element],
        name: str,
        label: str,
        recipe: dict[str, object] | None = None,
        planner: Planner | None = None,
    ) -> None:
        """Add new parts as a group and select them."""
        if not elements:
            return
        group = Group(new_id(), name, recipe)
        document = self.session.document.add(elements, group)
        if not document.name:
            document = replace(document, name=name)
        if len(document.elements) == len(elements):
            document = with_fitting_hoop(document)
        self.session.change(label, document, [e.id for e in elements], planner=planner)
        self.canvas.setFocus()

    def save(self) -> bool:
        if self.session.path is None:
            return self.save_as()
        return self._save_to(self.session.path)

    def save_as(self) -> bool:
        start = self.session.path or self._proposal(EXTENSION)
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save project"), str(start), f"{tr('Projects')} (*{EXTENSION})"
        )
        if not path:
            return False
        target = Path(path)
        if target.suffix.lower() != EXTENSION:
            target = target.with_name(target.name + EXTENSION)
        return self._save_to(target)

    def _save_to(self, path: Path) -> bool:
        document = self.session.document
        if not document.name:
            self.session.edit(tr("Rename"), lambda d: replace(d, name=path.stem))
        try:
            save_project(self.session.document, path)
        except OSError as error:
            self.show_error(tr("The project could not be saved."), error_text(error))
            return False
        log.info("saved %s", path)
        self.session.mark_saved(path)
        self.remember(path)
        self.statusBar().showMessage(tr("Saved: {name}", name=path.name), 4000)
        return True

    def export(self) -> None:
        """Write a file for the machine."""
        session = self.session
        dialog = ExportDialog(session.document, session.plan, session.issues, self.config, self)
        if dialog.exec():
            self.statusBar().showMessage(dialog.message, 10000)
        self._save_config()  # hoop codes may have been read even without saving
        dialog.deleteLater()

    def export_picture(self) -> None:
        document = self.session.document
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save as picture"), str(self._proposal(".png")), "PNG (*.png)"
        )
        if not path:
            return
        target = path if path.lower().endswith(".png") else path + ".png"
        image = render_image(self.session.plan, document, 12.0, background=document.background)
        if not image.save(target):
            self.show_error(tr("The file could not be saved."), target)
        else:
            log.info("written %s", target)

    def show_worksheet(self) -> None:
        session = self.session
        dialog = WorksheetDialog(session.document, session.plan, self._start_directory(), self)
        dialog.exec()
        dialog.deleteLater()

    def export_template(self) -> None:
        save_template(self.session.document, str(self._proposal("-template.svg")), self)

    def browse(self) -> None:
        dialog = BrowserDialog(Path(self._start_directory()), self)
        accepted = dialog.exec()
        self.config.last_directory = str(dialog.folder)
        if accepted and dialog.chosen is not None:
            self.open_file(dialog.chosen)
        dialog.deleteLater()

    def show_settings(self) -> None:
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            application = QApplication.instance()
            assert isinstance(application, QApplication)
            apply_theme(application, self.config.theme)
            self._refresh_icons()
        self._save_config()
        dialog.deleteLater()

    def _refresh_icons(self) -> None:
        """Icons follow the text colour of the theme."""
        for name, symbol in self._symbols.items():
            self.actions_by_name[name].setIcon(icon(symbol))
        self.simulation.refresh_icons()
        self.objects.list.rebuild()
        self.info.refresh()

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        for entry in self.config.recent_files:
            path = Path(entry)
            action = self.recent_menu.addAction(f"{path.name}   ({path.parent})")
            action.setEnabled(path.exists())
            action.triggered.connect(lambda _=False, p=path: self.open_file(p))
        if not self.config.recent_files:
            self.recent_menu.addAction(tr("No files yet")).setEnabled(False)

    # Editing -----------------------------------------------------------------------------

    def selected(self) -> list[Element]:
        chosen = self.session.selection
        return [e for e in self.session.document.elements if e.id in chosen]

    def select_all(self) -> None:
        self.session.select(e.id for e in self.session.document.elements if e.visible)

    def delete(self) -> None:
        ids = self.session.selection
        self.session.change(tr("Delete"), self.session.document.remove(ids), ())

    def duplicate(self) -> None:
        document, copies = self.session.document.duplicate(
            self.session.selection, translation(5.0, 5.0)
        )
        self.session.change(tr("Duplicate"), document, copies)

    def move_in_order(self, delta: int) -> None:
        ids = self.session.selection
        self.session.edit(tr("Change the order"), lambda d: d.move_in_order(ids, delta))

    def split(self) -> None:
        """Replace every selected element by its separate areas."""
        chosen = self.session.selection
        elements: list[Element] = []
        fresh: list[str] = []
        for element in self.session.document.elements:
            if element.id in chosen and _parts(element) > 1:
                assert isinstance(element, ShapeElement)
                pieces = [
                    replace(element, geometry=part, id=new_id())
                    for part in shapely.get_parts(element.geometry)
                ]
                elements.extend(pieces)
                fresh.extend(p.id for p in pieces)
            else:
                elements.append(element)
        document = self.session.document.with_elements(elements)
        self.session.change(tr("Split into parts"), document, fresh)

    def _transform(self, label: str, matrix: np.ndarray, ids: Sequence[str]) -> None:
        self.session.edit(label, lambda d: d.transform(ids, matrix))

    def _middle(self, ids: Sequence[str]) -> tuple[float, float]:
        bounds = self.session.document.bounds_of(ids)
        return bounds.centre if bounds is not None else (0.0, 0.0)

    def _targets(self) -> list[str]:
        """The selected parts, or everything if nothing is selected."""
        return list(self.session.selection) or [e.id for e in self.session.document.elements]

    def rotate(self, degrees: float) -> None:
        """Turn the selection, or everything, around its middle."""
        self.session.rotate(tr("Rotate"), self._targets(), degrees)

    def mirror(self, x: float, y: float) -> None:
        ids = list(self.session.selection)
        self._transform(tr("Mirror"), scaling(x, y, self._middle(ids)), ids)

    def centre(self) -> None:
        """Move the selection, or everything, to the middle of the hoop."""
        ids = self._targets()
        x, y = self._middle(ids)
        self._transform(tr("Centre"), translation(-x, -y), ids)

    # Window ---------------------------------------------------------------------------

    def show_help(self) -> None:
        rows = (
            (tr("Mouse wheel"), tr("Zoom in and out")),
            (tr("Middle mouse button, or space bar and drag"), tr("Move the view")),
            (tr("Click"), tr("Select a part together with its group")),
            (tr("Double click"), tr("Select a single part, or edit a monogram")),
            (tr("Drag a corner"), tr("Resize. With Shift freely, with Ctrl from the middle")),
            (tr("Drag the circle"), tr("Rotate. With Shift in steps of 15 degrees")),
            (tr("Arrow keys"), tr("Move by 1 mm. With Shift 10 mm, with Alt 0.1 mm")),
            (tr("Alt while moving"), tr("Do not catch the middle of the hoop")),
        )
        table = "".join(
            f"<tr><td><b>{left}</b>&nbsp;&nbsp;</td><td>{right}</td></tr>" for left, right in rows
        )
        QMessageBox.information(
            self, tr("Keyboard and mouse"), f'<table cellpadding="4">{table}</table>'
        )

    def show_log(self) -> None:
        dialog = LogDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def about(self) -> None:
        text = tr(
            "Shows and creates embroidery files for DST and JEF machines, "
            "from pictures, monograms and appliques."
        )
        QMessageBox.about(
            self,
            tr("About {name}", name=APP_NAME),
            f"<h3>{APP_NAME} {__version__}</h3><p>{text}</p>"
            "<p>Python, Qt (PySide6), NumPy, SciPy, Shapely, Pillow, pystitch, uharfbuzz</p>",
        )

    def _restore_window(self) -> None:
        window = self.config.window
        geometry = QByteArray.fromBase64(window.get("geometry", "").encode("ascii"))
        state = QByteArray.fromBase64(window.get("state", "").encode("ascii"))
        if geometry.isEmpty() or not self.restoreGeometry(geometry):
            self.resize(1360, 860)
        if not state.isEmpty():
            self.restoreState(state)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit_tool_bar()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_tool_bar()

    def _fit_tool_bar(self) -> None:
        """Leave out what matters least until the tool bar fits into the window.

        Otherwise it would lose its last button first, which is the main one here.
        """
        styles = Qt.ToolButtonStyle
        for spare, texts in ((True, True), (False, True), (False, False)):
            for action in self._spare:
                action.setVisible(spare)
            for button in self._labelled:
                button.setToolButtonStyle(
                    styles.ToolButtonTextBesideIcon if texts else styles.ToolButtonIconOnly
                )
            if self.tool_bar.sizeHint().width() <= self.width():
                break

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.confirm_discard():
            event.ignore()
            return
        self.config.window = {
            "geometry": bytes(self.saveGeometry().toBase64().data()).decode("ascii"),
            "state": bytes(self.saveState().toBase64().data()).decode("ascii"),
        }
        self._save_config()
        self.stop()
        log.info("window closed")
        event.accept()

    def stop(self) -> None:
        """End all background work."""
        self.simulation.pause()
        self.session.stop()
        self.canvas.stop()


def _parts(element: Element) -> int:
    if not isinstance(element, ShapeElement):
        return 1
    return int(shapely.get_num_geometries(element.geometry))


def with_fitting_hoop(document: Document) -> Document:
    """Choose a larger hoop if the design does not fit into the current one."""
    bounds = document.bounds_of()
    if bounds is None or document.hoop.fits(bounds.width, bounds.height):
        return document
    hoop = smallest_hoop(bounds.width, bounds.height)
    return replace(document, hoop_id=hoop.id) if hoop is not None else document


class Welcome(QWidget):
    """Shown in the middle of the drawing area while the design is empty."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("welcome")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(
            "#welcome { background: palette(window); border: 1px solid palette(mid);"
            " border-radius: 10px; }"
        )
        self.open_requested = QPushButton(icon("open"), tr("Open an embroidery file"))
        self.picture_requested = QPushButton(icon("image"), tr("Convert a picture"))
        self.monogram_requested = QPushButton(icon("monogram"), tr("Create a monogram"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        title = heading(tr("What would you like to do?"))
        layout.addWidget(title)
        row = QHBoxLayout()
        for button in (self.open_requested, self.picture_requested, self.monogram_requested):
            button.setIconSize(QSize(26, 26))
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(hint(tr("You can also drop files onto this window.")))
        self._area = parent
        parent.installEventFilter(self)
        self.adjustSize()

    def eventFilter(self, watched: object, event: object) -> bool:
        parent = self._area
        if watched is parent and event.type() == event.Type.Resize:  # type: ignore[attr-defined]
            self.move((parent.width() - self.width()) // 2, (parent.height() - self.height()) // 2)
        return False
