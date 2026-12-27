"""Display names for the values of the core packages. All of them can be translated."""

from __future__ import annotations

from vibe_embroidery.core.elements import CoverStitch, Element, ShapeElement, StitchType
from vibe_embroidery.core.hoops import HOOPS, Hoop, get_hoop
from vibe_embroidery.imaging.graphics import Use
from vibe_embroidery.imaging.lineart import LineStyle
from vibe_embroidery.lettering.frames import FrameShape
from vibe_embroidery.lettering.monogram import FrameStyle, Layout, LetterStyle
from vibe_embroidery.ui.i18n import tr

STITCH_TYPES = {
    StitchType.FILL: "Fill",
    StitchType.SATIN: "Satin",
    StitchType.FILL_SATIN: "Fill with satin border",
    StitchType.BORDER: "Satin border only",
    StitchType.RUN: "Running stitch",
    StitchType.APPLIQUE: "Applique",
}
COVERS = {
    CoverStitch.SATIN: "Satin, dense",
    CoverStitch.ZIGZAG: "Zigzag, open",
    CoverStitch.BLANKET: "Blanket stitch",
    CoverStitch.RUN: "Triple stitch, edge stays visible",
}
USES = {
    Use.EMBROIDER: "Embroider",
    Use.APPLIQUE: "Applique",
    Use.SKIP: "Leave out",
}
LINE_STYLES = {
    LineStyle.RUN: "Running stitch",
    LineStyle.SATIN: "Satin with a fixed width",
    LineStyle.MEASURED: "Satin as wide as in the picture",
}
LAYOUTS = {
    Layout.LINE: "Text in a line",
    Layout.ARC: "Text along an arc",
    Layout.CLASSIC: "Classic, middle letter larger",
    Layout.ROUND: "Three letters in a circle",
    Layout.DIAMOND: "Three letters in a diamond",
    Layout.OVERLAP: "Overlapping letters",
}
LETTER_STYLES = {
    LetterStyle.AUTO: "Automatic",
    LetterStyle.SATIN: "Satin",
    LetterStyle.FILL_SATIN: "Fill with satin border",
    LetterStyle.FILL: "Fill",
    LetterStyle.BORDER: "Outline only",
    LetterStyle.APPLIQUE: "Applique",
}
FRAMES = {
    FrameShape.NONE: "No frame",
    FrameShape.CIRCLE: "Circle",
    FrameShape.DOUBLE_CIRCLE: "Double circle",
    FrameShape.OVAL: "Oval",
    FrameShape.SQUARE: "Square",
    FrameShape.RECTANGLE: "Rectangle",
    FrameShape.ROUNDED: "Rounded rectangle",
    FrameShape.DIAMOND: "Diamond",
    FrameShape.SCALLOP: "Scalloped circle",
    FrameShape.HEART: "Heart",
    FrameShape.WREATH: "Laurel wreath",
}
FRAME_STYLES = {
    FrameStyle.SATIN: "Satin",
    FrameStyle.RUN: "Running stitch",
}
UNDERLAYS = {
    None: "Automatic",
    0: "None",
    1: "Light",
    2: "Normal",
    3: "Heavy",
}
PASSES = {
    1: "Once",
    2: "There and back",
    3: "Triple stitch",
}


def hoop_label(hoop_id: str) -> str:
    hoop = get_hoop(hoop_id)
    size = f"{hoop.width:g} x {hoop.height:g} mm"
    return f"{hoop.name} ({size})" if hoop.name else tr("Own size ({size})", size=size)


def hoop_entries(current: str = "") -> list[tuple[object, str]]:
    """All hoops, and the current one if it has a size of its own."""
    known: list[Hoop] = sorted(HOOPS, key=lambda h: h.id in ("A", "B", "C", "MB_M1"))
    entries: list[tuple[object, str]] = [(h.id, hoop_label(h.id)) for h in known]
    if current and current not in {h.id for h in HOOPS}:
        entries.append((current, hoop_label(current)))
    return entries


def type_name(element: Element) -> str:
    if isinstance(element, ShapeElement):
        return tr(STITCH_TYPES[element.settings.stitch_type])
    return tr("Finished stitches")
