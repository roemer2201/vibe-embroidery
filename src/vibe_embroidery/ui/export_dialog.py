"""Write the design as a file for the machine."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery import APP_NAME
from vibe_embroidery.core.checks import Issue, Severity
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.drives import machine_folder, removable_drives
from vibe_embroidery.core.hoops import HOOPS, JEF_PLACEHOLDER, choose_jef_code
from vibe_embroidery.core.stitchplan import Role, StitchPlan
from vibe_embroidery.formats import FormatError, WriteOptions, read_design, write_design
from vibe_embroidery.formats.base import ascii_name
from vibe_embroidery.ui import names
from vibe_embroidery.ui.i18n import error_text, integer, tr
from vibe_embroidery.ui.icons import icon
from vibe_embroidery.ui.info import issue_text, summary
from vibe_embroidery.ui.widgets import Choice, fit_height, hint, push_button, show_warning

log = logging.getLogger(__name__)

_OTHER = "other"


class ExportDialog(QDialog):
    """Format, place and options for the machine file."""

    def __init__(
        self,
        document: Document,
        plan: StitchPlan,
        issues: list[Issue],
        config: Config,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Save for the embroidery machine"))
        self._document = document
        self._plan = plan
        self._config = config
        self.written: Path | None = None

        self.jef = QRadioButton(tr("JEF - Janome, with thread colours (recommended)"))
        self.dst = QRadioButton(tr("DST - Tajima, without colours"))
        (self.dst if config.last_export_format == "dst" else self.jef).setChecked(True)
        self._formats = QButtonGroup(self)
        for button in (self.jef, self.dst):
            self._formats.addButton(button)
            button.toggled.connect(self._refresh)

        self.name = QLineEdit(ascii_name(document.name or tr("Untitled"), 40) or "design")
        self.name.textChanged.connect(self._refresh)
        self.place = Choice()
        self.place.chosen.connect(self._place_chosen)
        self._folder = Path(config.last_directory or Path.home())
        self._fill_places()
        self.browse = push_button(tr("Folder..."))
        self.browse.clicked.connect(self._browse)
        self.target = hint("")
        self.target.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.trims = QCheckBox(tr("Cut jump threads automatically"))
        self.trims.setChecked(config.export_trims)
        self.centre = QCheckBox(tr("Put the design into the middle of the hoop"))
        self.centre.setChecked(True)
        self.centre.toggled.connect(self._refresh)
        self.outside = hint(tr("Without this, parts of the design lie outside of the hoop."))

        self.hoop_note = QLabel()
        self.hoop_note.setWordWrap(True)
        self.learn = push_button(tr("Read the hoop code from a file..."), "learn")
        self.learn.clicked.connect(self._learn)

        self._make_layout(issues)
        self._refresh()
        fit_height(self, 580)

    def _make_layout(self, issues: list[Issue]) -> None:
        kind = QGroupBox(tr("Format"))
        rows = QVBoxLayout(kind)
        rows.addWidget(self.jef)
        rows.addWidget(self.dst)
        self.dst_hint = hint(
            tr("DST contains no colours. The machine shows its own, so keep the worksheet at hand.")
        )
        rows.addWidget(self.dst_hint)

        place = QGroupBox(tr("Save as"))
        form = QFormLayout(place)
        form.addRow(tr("Name"), self.name)
        row = QHBoxLayout()
        row.addWidget(self.place, 1)
        row.addWidget(self.browse)
        form.addRow(tr("Place"), row)
        form.addRow("", self.target)

        options = QGroupBox(tr("Options"))
        rows = QVBoxLayout(options)
        rows.addWidget(self.trims)
        rows.addWidget(self.centre)
        rows.addWidget(self.outside)

        self.hoop_box = QGroupBox(tr("Hoop"))
        rows = QVBoxLayout(self.hoop_box)
        rows.addWidget(self.hoop_note)
        rows.addWidget(self.learn, 0, Qt.AlignmentFlag.AlignLeft)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(hint(summary(self._plan.stats)))
        layout.addWidget(kind)
        layout.addWidget(place)
        layout.addWidget(options)
        layout.addWidget(self.hoop_box)
        notes = [i for i in issues if i.severity is not Severity.INFO]
        if any(block.role is Role.PLACEMENT for block in self._plan.colour_blocks):
            notes += [i for i in issues if i.code == "applique_stops"]
        for issue in notes:
            line = QHBoxLayout()
            symbol = QLabel()
            name, colour = {
                Severity.ERROR: ("error", "#c62f3b"),
                Severity.WARNING: ("warning", "#c98a10"),
                Severity.INFO: ("info", "#2f6fb3"),
            }[issue.severity]
            symbol.setPixmap(icon(name, colour).pixmap(20, 20))
            text = QLabel(issue_text(issue))
            text.setWordWrap(True)
            line.addWidget(symbol)
            line.addWidget(text, 1)
            layout.addLayout(line)
        layout.addStretch()
        layout.addWidget(self.buttons)

    # Target ------------------------------------------------------------------------

    def _fill_places(self) -> None:
        drives = removable_drives()
        log.debug("removable drives: %s", [str(drive.root) for drive in drives])
        entries: list[tuple[object, str]] = [
            (drive.root, tr("USB stick {name}", name=drive.label)) for drive in drives
        ]
        entries.append((_OTHER, tr("Other folder")))
        self.place.set_entries(entries)
        self.place.setCurrentIndex(0)

    def _place_chosen(self, value: object) -> None:
        if value == _OTHER:
            self._browse()
        self._refresh()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Folder"), str(self._folder))
        if folder:
            self._folder = Path(folder)
            self.place.set_value(_OTHER)
        self._refresh()

    @property
    def path(self) -> Path:
        extension = ".jef" if self.jef.isChecked() else ".dst"
        name = ascii_name(self.name.text(), 40)
        root = self.place.value
        folder = machine_folder(root) if isinstance(root, Path) else self._folder
        return folder / f"{name}{extension}"

    # Display -----------------------------------------------------------------------

    def _refresh(self) -> None:
        self.dst_hint.setVisible(self.dst.isChecked())
        self.hoop_box.setVisible(self.jef.isChecked())
        try:
            path = self.path
        except OSError as error:
            self.target.setText(error_text(error))
            self.save_button.setEnabled(False)
            return
        self.target.setText(str(path))
        hoop, bounds = self._document.hoop, self._plan.bounds
        inside = hoop.fits(*bounds.required_field(centre=False))
        self.outside.setVisible(not self.centre.isChecked() and not inside)
        self.save_button.setEnabled(bool(ascii_name(self.name.text(), 40)) and len(self._plan) > 0)
        self._show_hoop()

    def _show_hoop(self) -> None:
        document = self._document
        width, height = self._plan.bounds.required_field(self.centre.isChecked())
        choice = choose_jef_code(width, height, document.hoop, self._config.hoop_codes)
        label = names.hoop_label(document.hoop_id)
        learned = choice.documented and self._config.hoop_codes.get(document.hoop_id) == choice.code
        if not document.hoop.fits(width, height):
            text = tr("The design does not fit into the hoop {hoop}.", hoop=label)
        elif learned:
            text = tr(
                "Hoop {hoop}, code {code}, read from one of your files.",
                hoop=label, code=choice.code,
            )  # fmt: skip
        elif choice.documented and choice.code == document.hoop.jef_code:
            text = tr("The file is made for the hoop {hoop}.", hoop=label)
        elif choice.documented:
            # The smallest documented hoop is good enough for this design.
            other = next(h for h in HOOPS if h.jef_code == choice.code)
            text = tr(
                "The code for the hoop {hoop} is not publicly documented. The file will name "
                "the hoop {other}, which is large enough for this design.",
                hoop=label,
                other=names.hoop_label(other.id),
            )
        else:
            text = tr(
                "The JEF code for the hoop {hoop} is not publicly documented. The machine may "
                "not show the file. Open a JEF file that was made for this hoop to read the "
                "code from it, or use DST.",
                hoop=label,
            )
        self.hoop_note.setText(text)
        self.learn.setVisible(document.hoop.jef_code is None)

    def _learn(self) -> None:
        if learn_hoop_code(self._document.hoop_id, self._config, self):
            self._refresh()

    # Writing -----------------------------------------------------------------------

    def options(self) -> WriteOptions:
        return WriteOptions(
            name=ascii_name(self.name.text(), 40),
            trims=self.trims.isChecked(),
            centre=self.centre.isChecked(),
            hoop=self._document.hoop,
            learned_hoop_codes=self._config.hoop_codes,
        )

    def accept(self) -> None:
        if not self.save_button.isEnabled():
            return
        try:
            self._save()
        except (OSError, FormatError) as error:
            show_warning(self, tr("The file could not be saved.") + "\n\n" + error_text(error))

    def _save(self) -> None:
        path = self.path
        if path.exists():
            button = QMessageBox.StandardButton
            answer = QMessageBox.question(
                self,
                APP_NAME,
                tr("The file {name} already exists. Replace it?", name=path.name),
                button.Yes | button.No,
                button.No,
            )
            if answer != button.Yes:
                return
        root = self.place.value
        if isinstance(root, Path):
            if not any(drive.root == root for drive in removable_drives()):
                raise OSError(tr("The USB stick is no longer available."))
            machine_folder(root, create=True)
        report = write_design(self._plan, path, self.options())
        log.info("written %s: %s", path, report)
        self.written = path
        self._config.last_export_format = "jef" if self.jef.isChecked() else "dst"
        self._config.export_trims = self.trims.isChecked()
        if not isinstance(self.place.value, Path):
            self._config.last_directory = str(path.parent)
        self.message = tr(
            "Saved and checked: {path}, {count} stitches",
            path=path,
            count=integer(report.stitches),
        )
        if isinstance(self.place.value, Path):
            self.message += ". " + tr("Eject the stick before you pull it out.")
        super().accept()


def learn_hoop_code(hoop_id: str, config: Config, parent: QWidget) -> bool:
    """Ask for a JEF file that was made for a hoop and remember its hoop code."""
    label = names.hoop_label(hoop_id)
    path, _ = QFileDialog.getOpenFileName(
        parent,
        tr("Choose a JEF file for the hoop {hoop}", hoop=label),
        config.last_directory or str(Path.home()),
        "JEF (*.jef *.JEF *.jef+ *.JEF+)",
    )
    if not path:
        return False
    try:
        code = read_design(path).info.hoop_code
    except (OSError, FormatError) as error:
        show_warning(parent, error_text(error))
        return False
    if code is None:
        return False
    if code == JEF_PLACEHOLDER:
        show_warning(
            parent,
            tr("This file only contains the placeholder {code}. Choose another file.", code=code),
        )
        return False
    button = QMessageBox.StandardButton
    answer = QMessageBox.question(
        parent,
        APP_NAME,
        tr(
            "This file uses the hoop code {code}. Use it for the hoop {hoop} from now on?\n\n"
            "This is only right if the file was made for exactly this hoop.",
            code=code,
            hoop=label,
        ),
        button.Yes | button.No,
    )
    if answer != button.Yes:
        return False
    config.hoop_codes = {**config.hoop_codes, hoop_id: code}
    return True
