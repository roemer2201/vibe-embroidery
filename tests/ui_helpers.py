"""Shared pieces of the user interface tests."""

from shapely.geometry import box

from vibe_embroidery.core.elements import ShapeElement, StitchSettings, StitchType
from vibe_embroidery.core.threads import janome_chart

CHART = {t.code: t for t in janome_chart()}
RED, BLUE, BLACK = CHART["225"], CHART["207"], CHART["002"]


def square(x=0.0, y=0.0, size=20.0, thread=RED, kind=StitchType.FILL, name="square"):
    half = size / 2
    area = box(x - half, y - half, x + half, y + half)
    return ShapeElement(area, thread, StitchSettings(kind), name)


def settle(qtbot, window, timeout=20000):
    """Wait until stitches and drawing are up to date."""

    def idle():
        canvas = window.canvas
        return not (window.session.busy or canvas._painter.busy or canvas._refresh_timer.isActive())

    qtbot.waitUntil(idle, timeout=timeout)
