"""An overview of all embroidery files in a folder."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.document import DEFAULT_BACKGROUND
from vibe_embroidery.formats import FORMATS, FormatError, read_design
from vibe_embroidery.ui.i18n import error_text, tr
from vibe_embroidery.ui.icons import icon
from vibe_embroidery.ui.info import summary
from vibe_embroidery.ui.renderer import render_image
from vibe_embroidery.ui.widgets import push_button
from vibe_embroidery.ui.worker import Worker

log = logging.getLogger(__name__)

_TILE = 150
_MOST = 2000
_PATH = Qt.ItemDataRole.UserRole


def embroidery_files(folder: Path, deep: bool) -> list[Path]:
    """All readable embroidery files, sorted by name."""
    extensions = {f.extension for f in FORMATS}
    entries = folder.rglob("*") if deep else folder.iterdir()
    found = []
    try:
        for path in entries:
            if path.suffix.lower() in extensions and path.is_file():
                found.append(path)
                if len(found) >= _MOST:
                    break
    except OSError:
        log.warning("cannot read all of %s", folder)
    return sorted(found, key=lambda p: (str(p.parent).lower(), p.name.lower()))


class BrowserDialog(QDialog):
    """Thumbnails of a folder. After ``exec`` returns true, ``chosen`` is the file to open."""

    _tile_ready = Signal(int, str, QImage, str)

    def __init__(self, folder: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Overview of a folder"))
        self.folder = folder
        self.chosen: Path | None = None
        self._worker = Worker("browser", self)
        self._worker.busy_changed.connect(self._show_state)
        self._generation = 0
        self._tile_ready.connect(self._show_tile, Qt.ConnectionType.QueuedConnection)

        self.place = QLabel()
        change = push_button(tr("Folder..."), "open")
        change.clicked.connect(self._choose_folder)
        self.deep = QCheckBox(tr("Including subfolders"))
        self.deep.toggled.connect(self.reload)
        top = QHBoxLayout()
        top.addWidget(change)
        top.addWidget(self.place, 1)
        top.addWidget(self.deep)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setIconSize(QSize(_TILE, _TILE))
        self.list.setGridSize(QSize(_TILE + 24, _TILE + 48))
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.itemDoubleClicked.connect(self.accept)
        self.list.currentItemChanged.connect(self._show_details)

        self.details = QLabel()
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Close
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(self.details, 1)
        bottom.addWidget(self.buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.list, 1)
        layout.addLayout(bottom)
        self.resize(940, 680)
        self.reload()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Folder"), str(self.folder))
        if folder:
            self.folder = Path(folder)
            self.reload()

    def reload(self) -> None:
        """Read the folder again and draw all thumbnails in the background."""
        self._generation += 1
        self.place.setText(str(self.folder))
        self.list.clear()
        paths = embroidery_files(self.folder, self.deep.isChecked())
        empty = QPixmap(_TILE, _TILE)
        empty.fill(Qt.GlobalColor.transparent)
        for path in paths:
            item = QListWidgetItem(QIcon(empty), path.name)
            item.setData(_PATH, path)
            item.setToolTip(str(path))
            self.list.addItem(item)
        generation, ratio = self._generation, self.devicePixelRatioF()
        self._worker.start(lambda obsolete: self._draw_all(generation, paths, ratio, obsolete))
        self._show_details()

    def _draw_all(
        self, generation: int, paths: Sequence[Path], ratio: float, obsolete: Callable[[], bool]
    ) -> None:
        for number, path in enumerate(paths):
            if obsolete():
                return
            try:
                plan = read_design(path).plan
            except (OSError, FormatError) as error:
                image, text = QImage(), error_text(error)
            else:
                image, text = _tile(render_image(plan, None, 4.0, largest=600), ratio), ""
                text = summary(plan.stats)
            self._tile_ready.emit(generation, str(number), image, text)

    def _show_tile(self, generation: int, number: str, image: QImage, text: str) -> None:
        if generation != self._generation:
            return
        item = self.list.item(int(number))
        if item is None:
            return
        if image.isNull():
            item.setIcon(icon("warning", "#c98a10"))
        else:
            picture = QIcon(QPixmap.fromImage(image))
            picture.addPixmap(QPixmap.fromImage(image), QIcon.Mode.Selected)
            item.setIcon(picture)
        item.setToolTip(f"{item.data(_PATH)}\n{text}")
        if item is self.list.currentItem():
            self._show_details()

    def _show_details(self) -> None:
        item = self.list.currentItem()
        self.buttons.button(QDialogButtonBox.StandardButton.Open).setEnabled(item is not None)
        if item is not None:
            self.details.setText(item.toolTip().split("\n", 1)[-1])
        else:
            self._show_state()

    def _show_state(self) -> None:
        if self.list.currentItem() is None:
            count = self.list.count()
            self.details.setText(
                tr("{count} files", count=count) if count else tr("No embroidery files here.")
            )

    def accept(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.chosen = item.data(_PATH)
            super().accept()

    def done(self, result: int) -> None:
        self._worker.stop()
        super().done(result)


def _tile(picture: QImage, ratio: float) -> QImage:
    """A thumbnail on a light square."""
    size = round(_TILE * ratio)
    tile = QImage(size, size, QImage.Format.Format_RGB32)
    tile.fill(DEFAULT_BACKGROUND)
    scaled = picture.scaled(
        size - 8, size - 8, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )  # fmt: skip
    painter = QPainter(tile)
    painter.drawImage((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    tile.setDevicePixelRatio(ratio)
    return tile
