"""Main window, session, panels and files."""

import itertools
import threading
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QImage, QPainter
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox
from shapely.geometry import MultiPolygon, Point, box

from ui_helpers import BLACK, BLUE, RED, settle, square
from vibe_embroidery.core.checks import Issue, Severity, check_plan
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import ShapeElement, StitchElement, StitchSettings, StitchType
from vibe_embroidery.core.errors import AppError
from vibe_embroidery.core.project_io import load_project
from vibe_embroidery.core.stitchplan import StitchRun
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats import WriteOptions, write_design
from vibe_embroidery.ui import i18n, main_window
from vibe_embroidery.ui.info import issue_text
from vibe_embroidery.ui.main_window import MainWindow
from vibe_embroidery.ui.renderer import RenderOptions, paint, prepare, render_image
from vibe_embroidery.ui.session import Session
from vibe_embroidery.ui.worker import Worker

Button = QMessageBox.StandardButton


# Background work -----------------------------------------------------------------


def test_worker_delivers_only_the_latest_result(qtbot):
    worker = Worker("test")
    results, gate = [], threading.Event()
    worker.finished.connect(results.append)

    def slow(obsolete):
        gate.wait(5)
        return "old"

    worker.start(slow)
    with qtbot.waitSignal(worker.finished):
        worker.start(lambda obsolete: "new")
        gate.set()
    assert results == ["new"]
    assert not worker.busy
    worker.stop()


def test_worker_reports_errors(qtbot):
    worker = Worker("test")

    def broken(obsolete):
        raise AppError("the size of {name} is wrong", name="this")

    with qtbot.waitSignal(worker.failed) as caught:
        worker.start(broken)
    assert caught.args == ["The size of this is wrong"]
    worker.stop()
    worker.start(broken)  # has no effect any more
    assert not worker.busy


# Session -----------------------------------------------------------------------


@pytest.fixture
def session(qtbot, dialogs):
    result = Session()
    yield result
    result.stop()


def test_history(session, qtbot):
    first, second = square(name="one"), square(30, name="two")
    session.change("add one", session.document.add([first]), [first.id])
    session.change("add two", session.document.add([second]))
    assert (session.undo_label, session.redo_label) == ("add two", None)
    session.undo()
    assert len(session.document.elements) == 1
    assert session.redo_label == "add two"
    session.redo()
    assert len(session.document.elements) == 2
    session.undo()
    session.undo()
    session.undo()  # nothing left, no error
    assert session.document.elements == ()
    assert not session.modified


def test_quick_changes_of_one_kind_become_one_step(session):
    item = square()
    session.change("add", session.document.add([item]))
    for _ in range(5):
        session.edit("nudge", lambda d: d.recolour([item.id], BLUE), merge="nudge")
    session.undo()
    assert session.document.elements[0].thread is RED


def test_undo_stops_at_saved_document(session, tmp_path):
    item = square()
    session.open(Document().add([item]))
    session.edit("colour", lambda d: d.recolour([item.id], BLUE), merge="colour")
    session.mark_saved(tmp_path / "demo.vemb")
    session.edit("colour", lambda d: d.recolour([item.id], BLACK), merge="colour")
    session.undo()
    assert not session.modified
    assert session.document.elements[0].thread is BLUE


def test_edits_on_different_selections_are_separate(session):
    a, b = square(), square(30)
    session.open(Document().add([a, b]))
    for item in (a, b):
        session.select([item.id])
        session.edit("colour", lambda d: d.recolour(session.selection, BLUE), merge="colour")
    session.undo()
    assert [e.thread for e in session.document.elements] == [BLUE, RED]


def test_selection_is_limited_to_existing_elements(session):
    item = square()
    session.change("add", session.document.add([item]), [item.id, "unknown"])
    assert session.selection == {item.id}
    session.change("remove", session.document.remove([item.id]))
    assert session.selection == frozenset()


def test_plan_follows_the_document(session, qtbot):
    with qtbot.waitSignal(session.plan_changed, timeout=10000):
        session.change("add", session.document.add([square()]))
    assert session.planned is session.document
    assert len(session.plan.flat) > 100
    assert session.scene.count == len(session.plan.flat)


# Window ------------------------------------------------------------------------


def test_welcome_is_shown_until_there_is_content(window, qtbot):
    assert window.welcome.isVisible()
    window.add_elements([square()], "thing", "add")
    settle(qtbot, window)
    assert not window.welcome.isVisible()
    assert window.actions_by_name["export"].isEnabled()
    assert "20." in window.statusBar().findChildren(type(window._summary))[0].text()


def test_open_embroidery_files(window, qtbot, sample_plan, tmp_path):
    for extension in ("jef", "dst"):
        path = tmp_path / f"sample.{extension}"
        write_design(sample_plan, path)
        assert window.open_file(path)
        settle(qtbot, window)
        assert len(window.session.plan.flat) == len(sample_plan.flat)
        assert all(isinstance(e, StitchElement) for e in window.session.document.elements)
        assert not window.session.modified
    assert window.config.recent_files[0].endswith("sample.dst")


def test_open_editable_jef(window, qtbot, sample_plan, editable_jef):
    assert window.open_file(editable_jef)
    settle(qtbot, window)
    assert len(window.session.plan.flat) == len(sample_plan.flat)
    assert window.session.document.name == "editable"


def test_broken_file_shows_a_message(window, dialogs, tmp_path):
    path = tmp_path / "broken.jef"
    path.write_bytes(b"nonsense")
    assert not window.open_file(path)
    assert "broken.jef" in dialogs.messages[0]
    assert "Not a JEF file" in dialogs.messages[0]


def test_opening_a_file_shows_the_whole_hoop(window, qtbot, sample_plan, tmp_path):
    write_design(sample_plan, tmp_path / "a.jef")
    before = window.canvas.scale
    window.canvas.zoom(4.0)
    window.open_file(tmp_path / "a.jef")
    assert window.canvas.scale == pytest.approx(before)


def test_names_are_no_paths(window, dialogs, tmp_path):
    window.add_elements([square()], "one/two", "add")
    assert window._proposal(".vemb") == tmp_path / "one_two.vemb"


def test_large_designs_get_a_larger_hoop(window, qtbot, tmp_path):
    plan = Planner().plan(Document().add([square(size=190), square(0, 130, 40)]))
    write_design(plan, tmp_path / "large.dst")
    window.open_file(tmp_path / "large.dst")
    assert window.session.document.hoop_id == "RE28b"


def test_save_and_open_project(window, qtbot, dialogs, tmp_path):
    window.add_elements([square(name="first")], "My design", "add")
    dialogs.save = tmp_path / "project"
    assert window.save()
    assert not window.session.modified
    target = tmp_path / "project.vemb"
    assert load_project(target).elements[0].name == "first"
    window.new()
    assert window.session.document.elements == ()
    window.open_file(target)
    assert window.session.document.name == "My design"
    assert window.session.path == target


def test_unsaved_changes_are_not_lost_silently(window, dialogs):
    window.add_elements([square()], "thing", "add")
    dialogs.question = Button.Cancel
    window.new()
    assert window.session.document.elements
    dialogs.question = Button.Discard
    window.new()
    assert not window.session.document.elements


def test_an_empty_new_design_is_replaced_without_a_question(window, dialogs):
    window.properties.design.hoop.chosen.emit("RE28b")
    assert window.session.modified
    window.new()  # a question would fail here
    window.add_elements([square()], "thing", "add")
    window.delete()
    window.new()
    assert not window.session.modified


def test_deleting_last_saved_part_still_requires_confirmation(window, dialogs, tmp_path):
    window.add_elements([square()], "design", "add")
    dialogs.save = tmp_path / "demo.vemb"
    assert window.save()
    window.delete()
    dialogs.question = Button.Cancel
    window.new()
    assert window.session.modified
    assert window.session.path == dialogs.save


def test_insert_combines_designs(window, qtbot, sample_plan, tmp_path):
    window.add_elements([square()], "first", "add")
    write_design(sample_plan, tmp_path / "more.jef")
    assert window.insert_file(tmp_path / "more.jef")
    names = [g.name for g in window.session.document.groups.values()]
    assert names == ["first", "more"]
    assert len(window.session.document.elements) == 4


def test_inserted_projects_keep_their_groups(window, dialogs, tmp_path):
    recipe = {"type": "monogram", "text": "A"}
    window.add_elements([square()], "letters", "add", recipe)
    window.add_elements([square(30)], "more", "add")
    dialogs.save = tmp_path / "part.vemb"
    window.save()
    window.insert_file(tmp_path / "part.vemb")
    document = window.session.document
    assert [g.name for g in document.groups.values()] == ["letters", "more"] * 2
    assert sum(g.recipe is not None for g in document.groups.values()) == 2
    assert len({e.id for e in document.elements}) == 4
    assert len(window.session.selection) == 2


def test_dropped_files(window, qtbot, sample_plan, tmp_path):
    paths = []
    for name in ("a.jef", "b.dst"):
        write_design(sample_plan, tmp_path / name)
        paths.append(str(tmp_path / name))
    window.open_files(paths)
    assert [g.name for g in window.session.document.groups.values()] == ["a", "b"]


def test_cancel_open_cancels_the_whole_drop(window, dialogs, sample_plan, tmp_path):
    window.add_elements([square()], "original", "add")
    before = window.session.document
    paths = [tmp_path / "one.jef", tmp_path / "two.dst"]
    for path in paths:
        write_design(sample_plan, path)
    dialogs.question = Button.Cancel
    window.open_files([str(path) for path in paths])
    assert window.session.document is before


def test_editing_commands(window, qtbot):
    a, b = square(-30, 0, name="a"), square(30, 0, thread=BLUE, name="b")
    window.add_elements([a], "a", "add")
    window.add_elements([b], "b", "add")

    def names():
        return [e.name for e in window.session.document.elements]

    window.session.select([b.id])
    window.move_in_order(-1)
    assert names() == ["b", "a"]
    window.duplicate()
    assert names() == ["b", "a", "b"]
    assert len(window.session.selection) == 1
    window.delete()
    assert names() == ["b", "a"]
    window.select_all()
    assert len(window.session.selection) == 2
    window.rotate(90)
    bounds = window.session.document.bounds_of()
    assert (bounds.width, bounds.height) == pytest.approx((20.0, 80.0))
    window.mirror(1, -1)
    window.session.select([a.id])
    window.centre()
    assert window.session.document.element(a.id).bounds.centre == pytest.approx((0, 0), abs=1e-6)


def test_rotation_without_a_selection_turns_everything(window):
    right, left = (window.actions_by_name[n] for n in ("rotate_right", "rotate_left"))
    assert not right.isEnabled()  # there is nothing yet
    a, b = square(-30, 0, name="a"), square(30, 0, thread=BLUE, name="b")
    window.add_elements([a, b], "pair", "add")
    window.session.select([])
    middle = lambda e: window.session.document.element(e.id).bounds.centre  # noqa: E731
    right.trigger()
    assert middle(a) == pytest.approx((0, -30), abs=1e-6)
    assert middle(b) == pytest.approx((0, 30), abs=1e-6)
    assert not window.session.selection
    window.actions_by_name["undo"].trigger()
    assert middle(a) == pytest.approx((-30, 0), abs=1e-6)
    left.trigger()
    assert middle(a) == pytest.approx((0, 30), abs=1e-6)
    right.trigger()
    # With a selection, only this part turns around its own middle.
    window.session.select([a.id])
    before = window.session.document.element(b.id)
    right.trigger()
    assert middle(a) == pytest.approx((-30, 0), abs=1e-6)
    assert window.session.document.element(b.id) is before


@pytest.mark.parametrize("turns", [(90, -90), (90, 90, 90, 90)])
def test_full_turn_recovers_exact_saved_geometry_and_keeps_each_undo(window, turns):
    a, b = square(12.3, 25.9), square(31.5, 37.4, thread=BLUE)
    original = Document().add([a, b])
    window.session.open(original)
    for angle in turns:
        window.rotate(angle)
    for before, after in zip(original.elements, window.session.document.elements, strict=True):
        assert after.geometry.equals_exact(before.geometry, 0)
    assert not window.session.modified
    window.session.undo()
    assert window.session.modified
    window.rotate(turns[-1])
    assert not window.session.modified
    window.session.undo()
    window.session.redo()
    assert not window.session.modified


def test_turns_do_not_undo_an_intervening_edit_or_a_different_selection(window):
    a, b = square(-30, 0), square(30, 0, thread=BLUE)
    window.session.open(Document().add([a, b]))
    window.rotate(90)
    window.session.select([a.id])
    window.rotate(-90)
    assert window.session.document.element(b.id).bounds.centre == pytest.approx((0, 30))
    window.session.edit("rename", lambda doc: replace(doc, name="edited"))
    window.rotate(90)
    assert window.session.document.name == "edited"


@pytest.mark.parametrize("selected", [True, False])
def test_rotation_is_in_the_context_menu(window, monkeypatch, selected):
    shown = []

    class Menu(QMenu):  # a replaced QMenu.exec would be ignored and wait for a click
        def exec(self, *_):
            shown.extend(self.actions())

    monkeypatch.setattr(main_window, "QMenu", Menu)
    window.add_elements([square()], "thing", "add")
    if not selected:
        window.session.select([])
    window._context_menu(QPoint(5, 5))
    for name in ("rotate_left", "rotate_right"):
        assert window.actions_by_name[name] in shown
        assert window.actions_by_name[name].isEnabled()


@pytest.mark.parametrize("language", ["en", "de"])
def test_narrow_tool_bar_leaves_out_the_rotation_first(qtbot, qapp, dialogs, language):
    i18n.install(qapp, language)
    window = MainWindow(Config())
    qtbot.addWidget(window)
    window.show()
    bar, texts = window.tool_bar, Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    rotation = [bar.widgetForAction(action) for action in window._spare[:2]]
    export = bar.widgetForAction(bar.actions()[-1])

    def look(width):
        window.resize(width, 700)
        QApplication.processEvents()
        assert export.isVisible()
        shown = [button.isVisible() for button in rotation]
        return shown, window._labelled[0].toolButtonStyle() == texts

    window.resize(2000, 700)
    needed = bar.sizeHint().width()
    assert look(needed) == ([True, True], True)
    assert look(needed - 10) == ([False, False], True)
    without = bar.sizeHint().width()
    assert look(without - 10) == ([False, False], False)
    assert look(needed) == ([True, True], True)
    # The commands themselves stay in the menu and keep their keys.
    assert window.actions_by_name["rotate_left"].isVisible()


def test_split_into_parts(window):
    both = MultiPolygon([box(0, 0, 10, 10), box(20, 0, 30, 10)])
    window.add_elements([ShapeElement(both, RED, name="pair")], "pair", "add")
    assert window.actions_by_name["split"].isEnabled()
    window.split()
    assert len(window.session.document.elements) == 2
    assert len(window.session.selection) == 2
    assert not window.actions_by_name["split"].isEnabled()


def test_window_state_is_saved(window, tmp_path):
    window.close()
    config = Config.load()
    assert config.window["geometry"]
    assert config.window["state"]


def test_context_help_and_about(window, dialogs):
    window.show_help()
    window.about()
    assert "Mouse wheel" in dialogs.messages[0]
    assert "PySide6" in dialogs.messages[1]


def test_menus_have_unique_shortcuts(window):
    keys = [a.shortcut().toString() for a in window.actions_by_name.values()]
    keys = [k for k in keys if k]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("language", ["en", "de"])
def test_menu_letters_are_unique(qtbot, qapp, dialogs, tmp_path, language):
    i18n.install(qapp, language)
    other = MainWindow(Config())
    try:
        menus = [a.menu() for a in other.menuBar().actions()]
        for actions in [other.menuBar().actions(), *(m.actions() for m in menus)]:
            letters = [
                a.text().replace("&&", "").split("&")[1][0].lower()
                for a in actions
                if "&" in a.text()
            ]
            assert len(letters) == len(set(letters)), [a.text() for a in actions]
    finally:
        other.stop()
        i18n.install(qapp, "en")


# Panels ------------------------------------------------------------------------


def test_object_list_selects_hides_and_renames(window, qtbot):
    items = [square(-30, name="a"), square(30, thread=BLUE, name="b")]
    window.add_elements(items, "pair", "add")
    tree = window.objects.list
    heading = tree.topLevelItem(0)
    assert heading.text(0) == "pair"
    assert [heading.child(i).text(0) for i in range(2)] == ["a", "b"]
    assert heading.isSelected()

    tree.clearSelection()
    heading.child(1).setSelected(True)
    assert window.session.selection == {items[1].id}

    tree.itemClicked.emit(heading.child(0), 2)
    assert not window.session.document.elements[0].visible
    settle(qtbot, window)
    assert len(window.session.plan.colour_blocks) == 1

    tree.topLevelItem(0).setText(0, "new name")
    assert [g.name for g in window.session.document.groups.values()] == ["new name"]
    tree.topLevelItem(0).child(1).setText(0, "blue one")
    assert window.session.document.elements[1].name == "blue one"


def test_dragging_changes_the_sewing_order(window, monkeypatch):
    items = [square(30 * i - 30, name=n) for i, n in enumerate("abc")]
    for item in items:
        window.add_elements([item], item.name, "add")
    tree = window.objects.list
    window.session.select([items[2].id])
    target = tree.topLevelItem(0)
    position = QPointF(tree.visualItemRect(target).center())
    indicator = tree.DropIndicatorPosition.AboveItem
    monkeypatch.setattr(tree, "dropIndicatorPosition", lambda: indicator)
    event = QDropEvent(
        position,
        Qt.DropAction.MoveAction,
        QMimeData(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    tree.dropEvent(event)
    assert [e.name for e in window.session.document.elements] == ["c", "a", "b"]


def test_properties_change_the_selection(window, qtbot):
    window.add_elements([square()], "thing", "add")
    page = window.properties.selection

    def element():
        return window.session.document.elements[0]

    page.kind.chosen.emit(StitchType.FILL_SATIN)
    assert element().settings.stitch_type is StitchType.FILL_SATIN
    widgets = {name: widget for name, (_, widget) in page._controls.items()}
    assert widgets["line_width"].isVisibleTo(page)
    assert not widgets["run_length"].isVisibleTo(page)
    widgets["row_spacing"].setValue(0.4)
    assert element().settings.row_spacing == 0.4
    widgets["row_spacing"].setValue(widgets["row_spacing"].minimum())
    assert element().settings.row_spacing is None
    widgets["underlay"].chosen.emit(0)
    assert element().settings.underlay == 0
    page.thread_button.changed.emit(BLACK)
    assert element().thread == BLACK
    page.width_field.setValue(40)
    assert element().bounds.height == pytest.approx(40)
    page.locked.setChecked(False)
    page.width_field.setValue(20)
    assert (element().bounds.width, element().bounds.height) == pytest.approx((20, 40))
    page.x_field.setValue(-15)
    assert element().bounds.centre == pytest.approx((-15, 0))


def test_properties_of_appliques_and_lines(window):
    piece = square(kind=StitchType.APPLIQUE, size=40)
    window.add_elements([piece], "piece", "add")
    page = window.properties.selection
    assert page.patch.isVisibleTo(page)
    page.patch.changed.emit("#123456")
    assert window.session.document.elements[0].patch == "#123456"
    line = ShapeElement(Point(0, 0).buffer(20).exterior, RED, StitchSettings(StitchType.RUN))
    window.add_elements([line], "line", "add")
    assert page.kind.count() == 2


def test_design_page(window, dialogs, monkeypatch):
    page = window.properties.design
    page.hoop.chosen.emit("RE36b")
    assert window.session.document.hoop_id == "RE36b"
    page.fabric.chosen.emit("towel")
    assert window.session.document.fabric_id == "towel"
    page.background.changed.emit("#334455")
    assert window.session.document.background == "#334455"
    monkeypatch.setattr("vibe_embroidery.ui.properties.ask_size", lambda *a: (120.0, 90.0))
    page.hoop.chosen.emit("own")
    assert window.session.document.hoop.width == 120.0
    assert "120" in page.hoop.currentText()


def test_chosen_hoop_takes_the_design_after_rounding():
    line = np.array([[0.02, 0.0], [200.06, 139.9]])  # 200.04 mm, but 200.1 mm in the file
    document = Document(hoop_id="SQ20b").add([StitchElement((StitchRun(line),), RED)])
    chosen = main_window.with_fitting_hoop(document)
    assert chosen.hoop_id == "MB_M1"
    codes = [issue.code for issue in check_plan(Planner().plan(chosen), chosen)]
    assert "hoop" not in codes


def test_info_panel_lists_problems(window, qtbot):
    window.add_elements([square(size=300)], "huge", "add")
    settle(qtbot, window)
    texts = [window.info.issues.item(i).text() for i in range(window.info.issues.count())]
    assert any("does not fit" in t for t in texts)
    assert window.info.colours.topLevelItemCount() == 1


def test_issue_texts_are_translated(qapp, dialogs):
    i18n.install(qapp, "de")
    try:
        issue = Issue(Severity.WARNING, "applique_small", {"name": "Red"})
        assert "Rot" in issue_text(issue)
        values = {"width": 200.1, "height": 139.9, "hoop": "SQ20b"}
        assert "(200,1 x 139,9 mm)" in issue_text(Issue(Severity.ERROR, "hoop", values))
        assert i18n.number(1.5) == "1,5"
        assert i18n.tr("unknown text") == "unknown text"
    finally:
        i18n.install(qapp, "en")


# Drawing -----------------------------------------------------------------------


def _pixels(image):
    rows = np.frombuffer(image.constBits(), dtype=np.uint8)
    return rows.reshape(image.height(), image.bytesPerLine() // 4, 4)[:, : image.width()]


def test_picture_shows_the_thread_colour(qapp):
    document = Document().add([square(size=30)])
    plan = Planner().plan(document)
    pixels = _pixels(render_image(plan, document, 6.0))
    middle = pixels[80:120, 80:120].reshape(-1, 4).mean(axis=0)
    assert middle[2] > 150  # red
    assert middle[0] < 60
    assert pixels[2, 2, 3] == 0  # transparent outside


def test_simulation_adds_up_to_the_whole_picture(qapp):
    document = Document().add([square(size=20), square(5, 5, 20, BLUE, StitchType.SATIN)])
    plan = Planner().plan(document)
    scene = prepare(plan, document)

    def draw(*borders):
        image = QImage(240, 240, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        painter.translate(100, 100)
        painter.scale(6, 6)
        for first, last in itertools.pairwise(borders):
            paint(painter, scene, 6.0, RenderOptions(), first, last)
        painter.end()
        return _pixels(image).astype(int)

    count = scene.count
    whole, parts = draw(0, count), draw(0, 37, count // 3, count // 2, count)
    # Batches are cut at other places, so single pixels at crossings may differ.
    assert (np.abs(whole - parts).max(axis=2) > 40).mean() < 0.02


def test_applique_fabric_is_drawn(qapp):
    piece = replace(square(size=40, kind=StitchType.APPLIQUE), patch="#00ff00")
    document = Document().add([piece])
    pixels = _pixels(render_image(Planner().plan(document), document, 4.0))
    centre = pixels[pixels.shape[0] // 2, pixels.shape[1] // 2]
    assert centre[1] > 200
    assert centre[2] < 60


def test_save_as_picture(window, qtbot, dialogs, tmp_path):
    window.add_elements([square()], "thing", "add")
    settle(qtbot, window)
    dialogs.save = tmp_path / "picture"
    window.export_picture()
    with Image.open(tmp_path / "picture.png") as image:
        assert min(image.size) > 200


def test_command_line_file_argument(window, sample_plan, tmp_path):
    write_design(sample_plan, tmp_path / "x.jef", WriteOptions())
    urls = [QUrl.fromLocalFile(str(tmp_path / "x.jef"))]
    window.canvas.files_dropped.emit([u.toLocalFile() for u in urls])
    assert window.session.document.name == "x"
