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
    qtbot.waitUntil(lambda: not window.canvas.busy, timeout=timeout)
