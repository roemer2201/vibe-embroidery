"""Direct manipulation in the drawing area, and the simulation."""

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent

from ui_helpers import BLUE, settle, square
from vibe_embroidery.core.document import Document, document_from_plan
from vibe_embroidery.core.elements import StitchType
from vibe_embroidery.core.stitchplan import Role
from vibe_embroidery.digitize.planner import Planner

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier
ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def canvas(window, qtbot):
    """Two squares, each in a group of its own, nothing selected."""
    window.add_elements([square(-40, 0, name="a")], "a", "add")
    window.add_elements([square(40, 0, thread=BLUE, name="b")], "b", "add")
    window.session.select(())
    settle(qtbot, window)
    return window.canvas


def at(canvas, x, y):
    return canvas.to_screen(x, y).toPoint()


def element(canvas, name):
    return next(e for e in canvas._session.document.elements if e.name == name)


def drag(qtbot, canvas, start, end, modifier=Qt.KeyboardModifier.NoModifier):
    """Press, move in steps and release; positions are pixels."""
    qtbot.mousePress(canvas, LEFT, modifier, start)
    for share in (0.3, 0.7, 1.0):
        point = QPointF(start) + share * (QPointF(end) - QPointF(start))
        move(canvas, point, modifier)
    qtbot.mouseRelease(canvas, LEFT, modifier, end)


def move(canvas, point, modifier=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtCore import QEvent  # noqa: PLC0415
    from PySide6.QtGui import QMouseEvent  # noqa: PLC0415

    event = QMouseEvent(
        QEvent.Type.MouseMove, point, canvas.mapToGlobal(point), Qt.MouseButton.NoButton,
        LEFT, modifier,
    )  # fmt: skip
    canvas.mouseMoveEvent(event)


def test_click_selects_and_deselects(canvas, qtbot):
    session = canvas._session
    qtbot.mouseClick(canvas, LEFT, pos=at(canvas, -40, 0))
    assert session.selection == {element(canvas, "a").id}
    qtbot.mouseClick(canvas, LEFT, CTRL, at(canvas, 40, 0))
    assert len(session.selection) == 2
    qtbot.mouseClick(canvas, LEFT, CTRL, at(canvas, -40, 0))
    assert session.selection == {element(canvas, "b").id}
    qtbot.mouseClick(canvas, LEFT, pos=at(canvas, 0, 50))
    assert session.selection == frozenset()


def test_topmost_element_is_found(canvas, window):
    window.add_elements([square(-40, 0, 6, name="small")], "small", "add")
    assert canvas.element_at(canvas.to_screen(-40, 0)).name == "small"
    assert canvas.element_at(canvas.to_screen(-48, 0)).name == "a"
    assert canvas.element_at(canvas.to_screen(0, 0)) is None


def test_fit_tiny_selection_keeps_it_centred_at_the_zoom_limit(canvas, window):
    window.add_elements([square(50, -20, size=1)], "dot", "add")
    canvas.fit_design()
    centre = canvas.to_screen(50, -20)
    assert centre == QPointF(canvas.width() / 2, canvas.height() / 2)


def test_drag_moves(canvas, qtbot):
    start = at(canvas, -40, 0)
    drag(qtbot, canvas, start, start + QPoint(-40, 57), ALT)
    x, y = element(canvas, "a").bounds.centre
    assert x == pytest.approx(-40 - 40 / canvas.scale, abs=0.11)
    assert y == pytest.approx(57 / canvas.scale, abs=0.11)
    assert canvas._session.undo_label == "Move"


def test_moving_catches_the_middle_of_the_hoop(canvas, qtbot):
    start = at(canvas, -40, 0)
    near_middle = canvas.to_screen(0, 0).toPoint() + QPoint(3, -4)
    drag(qtbot, canvas, start, near_middle)
    assert element(canvas, "a").bounds.centre == pytest.approx((0, 0), abs=1e-6)


def test_corner_resizes_proportionally(canvas, qtbot):
    canvas._session.select([element(canvas, "a").id])
    bounds = element(canvas, "a").bounds
    corner = canvas._handle_points(bounds)["se"].toPoint()
    pixels = round(10 * canvas.scale)
    drag(qtbot, canvas, corner, corner + QPoint(pixels, 0))
    changed = element(canvas, "a").bounds
    assert changed.width == pytest.approx(20 + pixels / canvas.scale)
    assert changed.height == pytest.approx(changed.width)
    assert (changed.min_x, changed.min_y) == pytest.approx((bounds.min_x, bounds.min_y))


def test_side_and_modifiers_when_resizing(canvas, qtbot):
    canvas._session.select([element(canvas, "a").id])
    handles = canvas._handle_points(element(canvas, "a").bounds)
    east = handles["e"].toPoint()
    pixels = round(5 * canvas.scale)
    drag(qtbot, canvas, east, east + QPoint(pixels, 0), CTRL)
    changed = element(canvas, "a").bounds
    assert changed.width == pytest.approx(20 + 2 * pixels / canvas.scale)  # both sides move
    assert changed.height == pytest.approx(20)
    assert changed.centre == pytest.approx((-40, 0), abs=1e-6)


def test_rotation_handle(canvas, qtbot):
    canvas._session.select([element(canvas, "a").id])
    bounds = element(canvas, "a").bounds
    start = canvas._handle_points(bounds)["rotate"].toPoint()
    middle = canvas.to_screen(-40, 0)
    drag(qtbot, canvas, start, (middle + QPointF(60, -58)).toPoint(), SHIFT)
    turned = element(canvas, "a").bounds
    assert turned.width == pytest.approx(20 * np.sqrt(2), abs=1e-6)  # exactly 45 degrees


def test_band_selects_what_is_inside(canvas, qtbot):
    drag(qtbot, canvas, at(canvas, -60, -20), at(canvas, -20, 20))
    assert canvas._session.selection == {element(canvas, "a").id}
    drag(qtbot, canvas, at(canvas, -60, -20), at(canvas, 60, 20))
    assert len(canvas._session.selection) == 2


def test_arrow_keys(canvas, qtbot):
    canvas._session.select([element(canvas, "a").id])
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    qtbot.keyClick(canvas, Qt.Key.Key_Right, SHIFT)
    qtbot.keyClick(canvas, Qt.Key.Key_Up, ALT)
    assert element(canvas, "a").bounds.centre == pytest.approx((-29, -0.1))
    canvas._session.undo()  # quick steps belong together
    assert element(canvas, "a").bounds.centre == pytest.approx((-40, 0))
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    assert canvas._session.selection == frozenset()


def test_double_click_reaches_into_groups(window, qtbot):
    window.add_elements([square(-20, name="a"), square(20, name="b")], "both", "add")
    canvas = window.canvas
    qtbot.mouseClick(canvas, LEFT, pos=at(canvas, -20, 0))
    assert len(window.session.selection) == 2
    qtbot.mouseDClick(canvas, LEFT, pos=at(canvas, -20, 0))
    assert window.session.selection == {element(canvas, "a").id}


def test_wheel_zooms_around_the_pointer(canvas):
    position = QPointF(200, 150)
    before = canvas.to_mm(position)
    scale = canvas.scale
    event = QWheelEvent(
        position, canvas.mapToGlobal(position), QPoint(), QPoint(0, 240),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )  # fmt: skip
    canvas.wheelEvent(event)
    assert canvas.scale > 1.2 * scale
    assert canvas.to_mm(position) == pytest.approx(before)
    canvas.fit_hoop()
    assert canvas.scale == pytest.approx(scale)


def test_space_bar_pans(canvas, qtbot):
    before = canvas.to_screen(0, 0)
    qtbot.keyPress(canvas, Qt.Key.Key_Space)
    drag(qtbot, canvas, QPoint(100, 100), QPoint(160, 130))
    qtbot.keyRelease(canvas, Qt.Key.Key_Space)
    assert canvas.to_screen(0, 0) - before == QPointF(60, 30)
    assert canvas._session.selection == frozenset()


def test_stitches_from_files_can_be_selected(window, qtbot):
    plan = Planner().plan(Document().add([square(size=30)]))
    window.session.open(document_from_plan(plan, "file"))
    settle(qtbot, window)
    canvas = window.canvas
    assert canvas.element_at(canvas.to_screen(0, 0)) is not None
    assert canvas.element_at(canvas.to_screen(40, 40)) is None


def test_drawing_reaches_the_screen(canvas, window):
    picture = canvas.grab().toImage()
    ratio = picture.devicePixelRatio()
    point = canvas.to_screen(-40, 0) * ratio
    colour = picture.pixelColor(point.toPoint())
    assert colour.red() > 130
    assert colour.blue() < 90


# Simulation --------------------------------------------------------------------


def test_simulation_runs_to_the_end(canvas, window, qtbot):
    bar = window.simulation
    total = len(window.session.plan.flat)
    bar._speed.setCurrentIndex(bar._speed.count() - 1)
    assert bar.position is None
    bar.play()
    assert bar.playing
    qtbot.waitUntil(lambda: not bar.playing, timeout=20000)
    assert bar.position is None
    assert bar._slider.value == total


def test_simulation_can_be_moved_by_hand(canvas, window, qtbot):
    bar = window.simulation
    first = window.session.plan.colour_blocks[0].stitches
    bar._slider._move(10)
    assert bar.position == 10
    assert canvas._position == 10
    assert "Colour 1 of 2" in bar._colour.text()
    bar._jump(1)
    assert bar.position == first
    bar._jump(1)
    assert bar.position is None
    bar._jump(-1)
    assert bar.position == first
    settle(qtbot, window)
    assert canvas._frame.last == first
    # While watching, clicks do not change anything.
    qtbot.mouseClick(canvas, LEFT, pos=at(canvas, -40, 0))
    assert window.session.selection == frozenset()
    bar.show_all()
    assert canvas._position is None


def test_changes_end_the_simulation(canvas, window, qtbot):
    window.simulation._slider._move(10)
    window.add_elements([square(0, 40)], "c", "add")
    settle(qtbot, window)
    assert canvas._position is None


def test_simulation_explains_applique_steps(window, qtbot):
    window.add_elements([square(size=50, kind=StitchType.APPLIQUE)], "piece", "add")
    settle(qtbot, window)
    blocks = window.session.plan.colour_blocks
    assert [b.role for b in blocks] == [Role.PLACEMENT, Role.TACKDOWN, Role.COVER]
    window.simulation._slider._move(5)
    assert "lay the fabric" in window.simulation._colour.text()
