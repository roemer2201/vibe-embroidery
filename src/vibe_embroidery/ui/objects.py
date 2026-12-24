"""The list of all parts of a design in sewing order."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import replace

from PySide6.QtCore import QItemSelectionModel, QSize, Qt
from PySide6.QtGui import QAction, QDropEvent, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import Element
from vibe_embroidery.ui.i18n import integer, tr
from vibe_embroidery.ui.icons import icon, swatch
from vibe_embroidery.ui.names import type_name
from vibe_embroidery.ui.session import Session

_NAME, _TYPE, _EYE = range(3)
_IDS = Qt.ItemDataRole.UserRole
_GROUP = Qt.ItemDataRole.UserRole + 1


class ObjectList(QTreeWidget):
    """Shows the elements; neighbours of the same group have a common heading."""

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._updating = False
        self._collapsed: set[str] = set()
        self.setColumnCount(3)
        self.setHeaderLabels([tr("Name"), tr("Stitch type"), ""])
        self.setIconSize(QSize(18, 18))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.setUniformRowHeights(True)
        self.setIndentation(14)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_TYPE, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_EYE, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(_EYE, 30)
        self.itemClicked.connect(self._clicked)
        self.itemDoubleClicked.connect(self._double_clicked)
        self.itemChanged.connect(self._renamed)
        self.itemSelectionChanged.connect(self._selection_edited)
        self.itemCollapsed.connect(lambda item: self._collapsed.add(item.data(_NAME, _GROUP)))
        self.itemExpanded.connect(lambda item: self._collapsed.discard(item.data(_NAME, _GROUP)))
        session.document_changed.connect(self.rebuild)
        session.selection_changed.connect(self._show_selection)
        session.plan_changed.connect(self._show_counts)
        self.rebuild()

    # Content -----------------------------------------------------------------------

    def rebuild(self) -> None:
        self._updating = True
        scroll = self.verticalScrollBar().value()
        self.clear()
        document = self._session.document
        for group_id, members in _sections(document):
            parent: QTreeWidget | QTreeWidgetItem = self
            if group_id:
                parent = self._heading(document, group_id, members)
            for element in members:
                self._row(parent, element)
        self.verticalScrollBar().setValue(scroll)
        self._share_width()
        self._updating = False
        self._show_selection()
        self._show_counts()

    def _heading(
        self, document: Document, group_id: str, members: list[Element]
    ) -> QTreeWidgetItem:
        item = QTreeWidgetItem(self)
        name = document.groups[group_id].name if group_id in document.groups else ""
        item.setText(_NAME, name or tr("Group"))
        item.setData(_NAME, _IDS, [e.id for e in members])
        item.setData(_NAME, _GROUP, group_id)
        item.setIcon(_EYE, icon("eye" if any(e.visible for e in members) else "eye_off"))
        font = item.font(_NAME)
        font.setBold(True)
        item.setFont(_NAME, font)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setExpanded(group_id not in self._collapsed)
        return item

    def _row(self, parent: QTreeWidget | QTreeWidgetItem, element: Element) -> None:
        item = QTreeWidgetItem(parent)
        item.setText(_NAME, tr(element.name) if element.name else tr("Unnamed"))
        item.setIcon(_NAME, swatch(element.thread.hex))
        item.setText(_TYPE, type_name(element))
        item.setToolTip(_TYPE, type_name(element))
        item.setIcon(_EYE, icon("eye" if element.visible else "eye_off"))
        item.setData(_NAME, _IDS, [element.id])
        flags = item.flags() | Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags & ~Qt.ItemFlag.ItemIsDropEnabled)

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._share_width()
        super().resizeEvent(event)

    def _share_width(self) -> None:
        """The stitch type gets the space it needs, but never more than the name."""
        header = self.header()
        needed = max(self.sizeHintForColumn(_TYPE) + 6, header.sectionSizeHint(_TYPE))
        header.resizeSection(_TYPE, min(needed, int(0.42 * self.viewport().width())))

    def _items(self) -> Iterator[QTreeWidgetItem]:
        iterator = QTreeWidgetItemIterator(self)
        while item := iterator.value():
            yield item
            iterator += 1

    def _show_counts(self) -> None:
        counts: dict[str, int] = {}
        for step in self._session.plan:
            counts[step.element_id] = counts.get(step.element_id, 0) + len(step.run)
        self._updating = True
        for item in self._items():
            total = sum(counts.get(i, 0) for i in item.data(_NAME, _IDS))
            item.setToolTip(_NAME, tr("{count} stitches", count=integer(total)))
        self._updating = False

    # Selection ---------------------------------------------------------------------

    def _show_selection(self) -> None:
        if self._updating:
            return
        self._updating = True
        chosen = self._session.selection
        model = self.selectionModel()
        model.clearSelection()
        first: QTreeWidgetItem | None = None
        for item in self._items():
            ids = item.data(_NAME, _IDS)
            if ids and all(i in chosen for i in ids):
                item.setSelected(True)
                if first is None:
                    first = item
        if first is not None:
            index = self.indexFromItem(first)
            model.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.scrollToItem(first)
        self._updating = False

    def _chosen(self) -> set[str]:
        return {i for item in self.selectedItems() for i in item.data(_NAME, _IDS)}

    def _selection_edited(self) -> None:
        if not self._updating:
            self._updating = True
            self._session.select(self._chosen())
            self._updating = False

    # Editing -----------------------------------------------------------------------

    def _clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column != _EYE:
            return
        ids = item.data(_NAME, _IDS)
        document = self._session.document
        visible = any(e.visible for e in document.elements if e.id in ids)
        self._session.edit(
            tr("Hide") if visible else tr("Show"),
            lambda d: d.update(ids, lambda e: replace(e, visible=not visible)),
        )

    def _double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column == _NAME:
            self.editItem(item, _NAME)

    def _renamed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != _NAME:
            return
        text = item.text(_NAME).strip()
        group_id = item.data(_NAME, _GROUP)
        document = self._session.document
        if group_id:
            group = document.groups.get(group_id)
            if group is None or not text or text == group.name:
                return
            groups = {**document.groups, group_id: replace(group, name=text)}
            self._session.change(tr("Rename"), replace(document, groups=groups))
        else:
            ids = item.data(_NAME, _IDS)
            self._session.edit(
                tr("Rename"), lambda d: d.update(ids, lambda e: replace(e, name=text))
            )

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._session.select(())
        else:
            super().keyPressEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        """Move the selected parts to the marked place in the sewing order."""
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        chosen = self._chosen()
        order = [e.id for e in self._session.document.elements]
        moved = [i for i in order if i in chosen]
        rest = [i for i in order if i not in chosen]
        target = self.itemAt(event.position().toPoint())
        index = len(rest)
        if target is not None:
            ids = [i for i in target.data(_NAME, _IDS) if i not in chosen]
            if not ids:
                return
            above = self.dropIndicatorPosition() == (
                QAbstractItemView.DropIndicatorPosition.AboveItem
            )
            index = rest.index(ids[0]) if above else rest.index(ids[-1]) + 1
        reordered = rest[:index] + moved + rest[index:]
        if reordered != order:
            self._session.edit(tr("Change the order"), lambda d: d.reorder(reordered))


def _sections(document: Document) -> Iterator[tuple[str, list[Element]]]:
    for group, members in itertools.groupby(document.elements, key=lambda e: e.group):
        yield group, list(members)


class ObjectPanel(QWidget):
    """The list with buttons for the most common actions."""

    def __init__(
        self, session: Session, actions: list[QAction], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.list = ObjectList(session)
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        for action in actions:
            button = QToolButton()
            button.setDefaultAction(action)
            buttons.addWidget(button)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 8)
        layout.addWidget(self.list)
        layout.addLayout(buttons)
