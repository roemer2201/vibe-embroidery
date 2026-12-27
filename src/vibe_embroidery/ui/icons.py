"""Icons, drawn as simple line graphics in the text colour of the theme."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS: dict[str, str] = {
    "new": '<path d="M14 3H6v18h12V7z"/><path d="M14 3v4h4"/><path d="M12 11v6M9 14h6"/>',
    "open": '<path d="M3 19V5h6l2 3h9v3"/><path d="M3 19l3-8h16l-3 8z"/>',
    "save": '<path d="M4 4h13l3 3v13H4z"/><path d="M8 4v5h7V4M7 20v-7h10v7"/>',
    "export": '<path d="M12 3v11M8 10l4 4 4-4"/><path d="M4 15v5h16v-5"/>',
    "usb": (
        '<path d="M12 21V4M9 7l3-4 3 4"/><path d="M12 17l-5-3v-3M12 15l5-3V9"/><circle '
        'cx="7" cy="10" r="1.4"/><rect x="15.6" y="6.4" width="2.8" height="2.8"/><circle '
        'cx="12" cy="21" r="1.4"/>'
    ),
    "image": (
        '<rect x="3" y="4" width="18" height="16" rx="1.5"/><circle cx="8.5" cy="9.5" '
        'r="1.7"/><path d="M3 17l5-5 4 4 3-3 6 6"/>'
    ),
    "monogram": '<circle cx="12" cy="12" r="9.5"/><path d="M8 17l4-11 4 11M9.5 13h5"/>',
    "undo": '<path d="M4 9h11a5 5 0 0 1 0 10h-5"/><path d="M8 5L4 9l4 4"/>',
    "redo": '<path d="M20 9H9a5 5 0 0 0 0 10h5"/><path d="M16 5l4 4-4 4"/>',
    "delete": '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6"/>',
    "duplicate": ('<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V4H4v12h4"/>'),
    "split": (
        '<rect x="3" y="3" width="8" height="8"/><rect x="13" y="13" width="8" height="8"/>'
        '<path d="M15 5h4v4M9 19H5v-4"/>'
    ),
    "up": '<path d="M12 20V5M6 11l6-6 6 6"/>',
    "down": '<path d="M12 4v15M6 13l6 6 6-6"/>',
    "eye": (
        '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'
    ),
    "eye_off": (
        '<path d="M4 4l16 16M9.5 5.4A10 10 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3 3.6M6 '
        '7.3A17 17 0 0 0 2 12s4 7 10 7a10 10 0 0 0 4-.9"/>'
    ),
    "zoom_fit": (
        '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/><rect x="8.5" y="8.5" width="7" '
        'height="7"/>'
    ),
    "zoom_in": (
        '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M7.5 10.5h6M10.5 7.5v6"/>'
    ),
    "zoom_out": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M7.5 10.5h6"/>',
    "thread": ('<path d="M6 3h12M6 21h12M8 3v18M16 3v18"/><path d="M8 7l8 2M8 11l8 2M8 15l8 2"/>'),
    "points": (
        '<path d="M4 18L9 7l5 9 6-11"/><g fill="currentColor"><circle cx="4" cy="18" '
        'r="1.8"/><circle cx="9" cy="7" r="1.8"/><circle cx="14" cy="16" r="1.8"/><circle '
        'cx="20" cy="5" r="1.8"/></g>'
    ),
    "jumps": (
        '<path d="M3 17c4 0 3-10 9-10s5 10 9 10" stroke-dasharray="2.5 2.5"/><circle '
        'cx="3.5" cy="17" r="1.5"/><circle cx="20.5" cy="17" r="1.5"/>'
    ),
    "grid": '<path d="M3 3h18v18H3zM9 3v18M15 3v18M3 9h18M3 15h18"/>',
    "hoop": (
        '<rect x="4" y="3" width="16" height="16" rx="4"/><rect x="7" y="6" width="10" '
        'height="10" rx="2"/><path d="M10 19v2.5h4V19"/>'
    ),
    "play": '<path d="M7 4l13 8-13 8z" fill="currentColor"/>',
    "pause": '<path d="M7 4h3.5v16H7zM13.5 4H17v16h-3.5z" fill="currentColor"/>',
    "first": '<path d="M6 5v14M19 5l-9 7 9 7z" fill="currentColor"/>',
    "last": '<path d="M18 5v14M5 5l9 7-9 7z" fill="currentColor"/>',
    # A quarter turn of a shape, because round arrows look like "undo" and "redo".
    "rotate_left": (
        '<rect x="12" y="11" width="9" height="9" rx="1"/>'
        '<path d="M17 4h-3a8 8 0 0 0-8 8v3"/><path d="M9.5 11.5L6 15l-3.5-3.5"/>'
    ),
    "rotate_right": (
        '<rect x="3" y="11" width="9" height="9" rx="1"/>'
        '<path d="M7 4h3a8 8 0 0 1 8 8v3"/><path d="M14.5 11.5L18 15l3.5-3.5"/>'
    ),
    "flip_h": '<path d="M12 3v18" stroke-dasharray="2.5 2"/><path d="M9 7v10H3zM15 7v10h6z"/>',
    "flip_v": '<path d="M3 12h18" stroke-dasharray="2.5 2"/><path d="M7 9h10V3zM7 15h10v6z"/>',
    "centre": '<circle cx="12" cy="12" r="3"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/>',
    "edit": '<path d="M4 20l1-5L16 4l4 4L9 19z"/><path d="M13.5 6.5l4 4"/>',
    "log": '<path d="M4 3h16v18H4z"/><path d="M7.5 8h3M7.5 12h3M7.5 16h3M13 8h4M13 12h4M13 16h4"/>',
    "worksheet": (
        '<rect x="5" y="4" width="14" height="17" rx="1.5"/><path d="M9 2.5h6v3H9z"/><path '
        'd="M8.5 10h7M8.5 13.5h7M8.5 17h4"/>'
    ),
    "cut": (
        '<circle cx="6" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M8.2 16.2L20 '
        '5M8.2 7.8L20 19"/>'
    ),
    "settings": (
        '<path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="3"/><circle '
        'cx="8" cy="17" r="3"/>'
    ),
    "help": (
        '<circle cx="12" cy="12" r="9.5"/><path d="M9.3 9.5a2.8 2.8 0 1 1 3.9 '
        '2.6c-.8.4-1.2.9-1.2 1.9"/><path d="M12 17.2v.1"/>'
    ),
    "error": '<circle cx="12" cy="12" r="9.5"/><path d="M8.5 8.5l7 7M15.5 8.5l-7 7"/>',
    "warning": '<path d="M12 3.5L22 20H2z"/><path d="M12 10v5M12 17.3v.1"/>',
    "info": '<circle cx="12" cy="12" r="9.5"/><path d="M12 11v6M12 7.5v.1"/>',
    "ok": '<circle cx="12" cy="12" r="9.5"/><path d="M7.5 12.5l3 3 6-7"/>',
    "learn": (
        '<path d="M4 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v12a2 2 0 0 '
        '1 2-2h6z"/>'
    ),
}


def names() -> list[str]:
    return sorted(_PATHS)


@lru_cache(maxsize=256)
def _pixmap(name: str, colour: str, size: int, ratio: float) -> QPixmap:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" '
        f'stroke-linejoin="round">{_PATHS[name]}</svg>'
    ).replace("currentColor", colour)
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("ascii"))).render(
        painter, QRectF(0, 0, pixmap.width(), pixmap.height())
    )
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def icon(name: str, colour: str | None = None) -> QIcon:
    """An icon that matches the current theme, or in a fixed colour."""
    palette = QGuiApplication.palette()
    normal = colour or palette.color(QPalette.ColorRole.ButtonText).name()
    selected = colour or palette.color(QPalette.ColorRole.HighlightedText).name()
    result = QIcon()
    for size in (18, 24, 36):
        for ratio in (1.0, 2.0):
            result.addPixmap(_pixmap(name, normal, size, ratio), QIcon.Mode.Normal)
            result.addPixmap(_pixmap(name, selected, size, ratio), QIcon.Mode.Selected)
    disabled = QPixmap(_pixmap(name, normal, 24, 2.0).size())
    disabled.fill(Qt.GlobalColor.transparent)
    painter = QPainter(disabled)
    painter.setOpacity(0.3)
    painter.drawPixmap(0, 0, 48, 48, _pixmap(name, normal, 24, 2.0))
    painter.end()
    disabled.setDevicePixelRatio(2.0)
    result.addPixmap(disabled, QIcon.Mode.Disabled)
    return result


def app_icon() -> QIcon:
    """The icon of the application."""
    data = (resources.files("vibe_embroidery.ui") / "data" / "icon.svg").read_bytes()
    renderer = QSvgRenderer(QByteArray(data))
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        result.addPixmap(pixmap)
    return result


def swatch(colour: str, size: int = 18) -> QIcon:
    """A coloured square with a thin border."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(colour))
    painter.setPen(QColor(110, 110, 110))
    painter.drawRoundedRect(2, 2, size * 2 - 4, size * 2 - 4, 6, 6)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    result = QIcon(pixmap)
    result.addPixmap(pixmap, QIcon.Mode.Selected)  # never tinted
    return result
