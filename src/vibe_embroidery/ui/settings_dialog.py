"""Settings of the application."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.config import Config
from vibe_embroidery.core.fabrics import FABRICS
from vibe_embroidery.core.hoops import HOOPS
from vibe_embroidery.ui import names
from vibe_embroidery.ui.export_dialog import learn_hoop_code
from vibe_embroidery.ui.i18n import LANGUAGES, tr
from vibe_embroidery.ui.widgets import Choice, fit_height, hint, push_button


class SettingsDialog(QDialog):
    """Language, appearance, presets for new designs and hoop codes."""

    def __init__(self, config: Config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Settings"))
        self._config = config
        self._original_codes = dict(config.hoop_codes)
        self.language = Choice([("", tr("Like the system")), *LANGUAGES.items()])
        self.language.set_value(config.language)
        themes = {"auto": "Like the system", "light": "Light theme", "dark": "Dark theme"}
        self.theme = Choice((value, tr(text)) for value, text in themes.items())
        self.theme.set_value(config.theme)
        self.hoop = Choice(names.hoop_entries(config.hoop_id))
        self.hoop.set_value(config.hoop_id)
        self.fabric = Choice((f.id, tr(f.name)) for f in FABRICS)
        self.fabric.set_value(config.fabric_id)

        look = QGroupBox(tr("Appearance"))
        form = QFormLayout(look)
        form.addRow(tr("Language"), self.language)
        form.addRow(tr("Colours"), self.theme)
        form.addRow("", hint(tr("A new language appears after the next start.")))
        presets = QGroupBox(tr("For new designs"))
        form = QFormLayout(presets)
        form.addRow(tr("Hoop"), self.hoop)
        form.addRow(tr("Fabric"), self.fabric)

        codes = QGroupBox(tr("Hoop codes for JEF files"))
        column = QVBoxLayout(codes)
        column.addWidget(
            hint(
                tr(
                    "JEF files name the hoop by a number. The numbers of the larger hoops are "
                    "not publicly known, but can be read from files that were made for them."
                )
            )
        )
        self.codes = QTreeWidget()
        self.codes.setHeaderLabels([tr("Hoop"), tr("Code"), tr("Origin")])
        self.codes.setRootIsDecorated(False)
        self.codes.setMinimumHeight(190)
        self.codes.currentItemChanged.connect(self._show_buttons)
        column.addWidget(self.codes)
        row = QHBoxLayout()
        self.learn = push_button(tr("Read from a file..."))
        self.learn.clicked.connect(self._learn)
        self.forget = push_button(tr("Forget"))
        self.forget.clicked.connect(self._forget)
        row.addWidget(self.learn)
        row.addWidget(self.forget)
        row.addStretch()
        column.addLayout(row)
        self._fill_codes()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for part in (look, presets, codes):
            layout.addWidget(part)
        layout.addWidget(buttons)
        fit_height(self, 640)

    def _fill_codes(self, current: str = "") -> None:
        self.codes.clear()
        for hoop in HOOPS:
            learned = self._config.hoop_codes.get(hoop.id)
            code, origin = "-", tr("not known")
            if learned is not None:
                code, origin = str(learned), tr("read from a file")
            elif hoop.jef_code is not None:
                code, origin = str(hoop.jef_code), tr("publicly documented")
            item = QTreeWidgetItem(self.codes, [names.hoop_label(hoop.id), code, origin])
            item.setData(0, 256, hoop.id)
            if hoop.id == current:
                self.codes.setCurrentItem(item)
        for column in range(3):
            self.codes.resizeColumnToContents(column)
        self._show_buttons()

    def _current(self) -> str:
        item = self.codes.currentItem()
        return str(item.data(0, 256)) if item is not None else ""

    def _show_buttons(self) -> None:
        hoop_id = self._current()
        self.learn.setEnabled(bool(hoop_id))
        self.forget.setEnabled(hoop_id in self._config.hoop_codes)

    def _learn(self) -> None:
        hoop_id = self._current()
        if learn_hoop_code(hoop_id, self._config, self):
            self._fill_codes(hoop_id)

    def _forget(self) -> None:
        hoop_id = self._current()
        self._config.hoop_codes = {k: v for k, v in self._config.hoop_codes.items() if k != hoop_id}
        self._fill_codes(hoop_id)

    def accept(self) -> None:
        self._config.language = str(self.language.value or "")
        self._config.theme = str(self.theme.value)
        self._config.hoop_id = str(self.hoop.value)
        self._config.fabric_id = str(self.fabric.value)
        super().accept()

    def reject(self) -> None:
        self._config.hoop_codes = self._original_codes
        super().reject()
