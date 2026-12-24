"""Appearance: one consistent style on all platforms, light or dark."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

ACCENT = "#2f6fb3"

_LIGHT = {
    "window": "#f3f4f6", "base": "#ffffff", "alternate": "#f0f2f5", "text": "#20242a",
    "button": "#fafbfc", "faded": "#8b929c", "border": "#d3d7dd", "hover": "#e6ebf2",
    "highlight": ACCENT, "on_highlight": "#ffffff", "link": "#1f5fa3", "canvas": "#dfe2e7",
}  # fmt: skip
_DARK = {
    "window": "#24272c", "base": "#1b1d21", "alternate": "#22252a", "text": "#e4e7eb",
    "button": "#2e3238", "faded": "#858c97", "border": "#3d424a", "hover": "#383d45",
    "highlight": "#3d7fc6", "on_highlight": "#ffffff", "link": "#7db4ee", "canvas": "#17191c",
}  # fmt: skip

_STYLE = """
QToolBar {{ border: 0; border-bottom: 1px solid {border}; spacing: 2px; padding: 4px 6px; }}
QToolButton {{ border: 1px solid transparent; border-radius: 5px; padding: 4px; }}
QToolButton:hover {{ background: {hover}; }}
QToolButton:pressed, QToolButton:checked {{ background: {hover}; border-color: {border}; }}
QToolButton[role="field"] {{ border-color: {border}; background: {base}; padding: 3px 7px; }}
QToolButton[role="field"]:hover {{ background: {hover}; }}
QToolButton[role="field"]:disabled {{ color: {faded}; }}
QToolButton[role="main"] {{ background: {highlight}; color: {on_highlight}; padding: 5px 12px;
  font-weight: 600; }}
QToolButton[role="main"]:hover {{ background: {link}; }}
QToolButton[role="main"]:disabled {{ background: {button}; color: {faded};
  border-color: {border}; }}
QDockWidget::title {{ padding: 7px 8px; font-weight: 600; }}
QStatusBar {{ border-top: 1px solid {border}; }}
QTreeWidget, QTableWidget, QListWidget {{ border: 1px solid {border}; border-radius: 5px; }}
QTreeWidget::item {{ padding: 3px 2px; }}
QGroupBox {{ border: 1px solid {border}; border-radius: 6px; margin-top: 10px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; font-weight: 600; }}
QPushButton {{ border: 1px solid {border}; border-radius: 5px; padding: 6px 14px;
  background: {button}; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:default {{ background: {highlight}; color: {on_highlight}; border-color: {highlight}; }}
QPushButton:disabled {{ color: {faded}; }}
QLineEdit, QAbstractSpinBox, QComboBox {{ border: 1px solid {border}; border-radius: 5px;
  background: {base}; padding: 4px 7px; min-height: 18px;
  selection-background-color: {highlight}; }}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus {{ border-color: {highlight}; }}
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{ color: {faded};
  background: {window}; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border;
  border: 0; width: 18px; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin: 2px 2px 0 0; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 2px 2px 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {hover}; }}
QAbstractSpinBox::up-arrow {{ image: url({images}/up.svg); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url({images}/down.svg); width: 9px; height: 9px; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox::down-arrow {{ image: url({images}/down.svg); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ border: 1px solid {border}; background: {base}; }}
QCheckBox, QRadioButton {{ spacing: 7px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px;
  border: 1px solid {faded}; background: {base}; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked {{ background: {highlight}; border-color: {highlight};
  image: url({images}/check.svg); }}
QRadioButton::indicator:checked {{ background: {highlight}; border-color: {highlight};
  image: url({images}/dot.svg); }}
QLabel[role="hint"] {{ color: {faded}; }}
QLabel[role="heading"] {{ font-size: 15px; font-weight: 600; }}
QSplitter::handle {{ background: {border}; }}
"""

_current = dict(_LIGHT)


def apply_theme(application: QApplication, theme: str = "auto") -> None:
    """Install the style. ``theme`` is auto, light or dark."""
    global _current  # noqa: PLW0603
    dark = theme == "dark"
    if theme == "auto":
        dark = QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Dark
    colours = _DARK if dark else _LIGHT
    _current = dict(colours)
    application.setStyle(QStyleFactory.create("Fusion"))
    palette = QPalette()
    role = QPalette.ColorRole
    for target, name in (
        (role.Window, "window"), (role.WindowText, "text"), (role.Base, "base"),
        (role.AlternateBase, "alternate"), (role.Text, "text"), (role.Button, "button"),
        (role.ButtonText, "text"), (role.Highlight, "highlight"),
        (role.HighlightedText, "on_highlight"), (role.ToolTipBase, "base"),
        (role.ToolTipText, "text"), (role.PlaceholderText, "faded"), (role.Link, "link"),
        (role.Mid, "border"), (role.Midlight, "hover"), (role.Dark, "border"),
    ):  # fmt: skip
        palette.setColor(target, QColor(colours[name]))
    for target in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, target, QColor(colours["faded"]))
    application.setPalette(palette)
    images = Path(__file__).with_name("data").as_posix()
    application.setStyleSheet(_STYLE.format(images=images, **colours))


def colour(name: str) -> QColor:
    """A colour of the current theme."""
    return QColor(_current[name])
