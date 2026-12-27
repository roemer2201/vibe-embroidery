"""Key figures, problems and the colour sequence of a design."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery.core.checks import MESSAGES, Issue, Severity
from vibe_embroidery.core.stitchplan import PlanStats
from vibe_embroidery.ui.i18n import integer, number, tr
from vibe_embroidery.ui.icons import icon, swatch
from vibe_embroidery.ui.session import Session
from vibe_embroidery.ui.widgets import heading, thread_label

_ICONS = {
    Severity.ERROR: ("error", "#c62f3b"),
    Severity.WARNING: ("warning", "#c98a10"),
    Severity.INFO: ("info", "#2f6fb3"),
}


def issue_text(issue: Issue) -> str:
    def text(value: object) -> object:
        if isinstance(value, float):
            return number(value)
        return tr(value) if isinstance(value, str) and value else value

    return tr(MESSAGES[issue.code], **{key: text(value) for key, value in issue.values.items()})


def duration(minutes: float) -> str:
    whole = max(1, round(minutes))
    if whole < 60:
        return tr("about {minutes} min", minutes=whole)
    return tr("about {hours} h {minutes} min", hours=whole // 60, minutes=whole % 60)


def summary(stats: PlanStats) -> str:
    """The most important figures in one line."""
    count = stats.colour_changes + 1
    parts = (
        f"{number(stats.bounds.width)} x {number(stats.bounds.height)} mm",
        tr("{count} stitches", count=integer(stats.stitches)),
        tr("1 colour") if count == 1 else tr("{count} colours", count=count),
        duration(stats.minutes),
    )
    return "   ".join(parts)


class InfoPanel(QWidget):
    """Everything worth knowing before the design goes to the machine."""

    place_chosen = Signal(float, float)  # a problem was clicked that has a position

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._figures = {name: QLabel() for name in ("size", "stitches", "trims", "thread", "time")}
        form = QFormLayout()
        form.setVerticalSpacing(3)
        for name, text in (
            ("size", tr("Size")),
            ("stitches", tr("Stitches")),
            ("trims", tr("Thread cuts")),
            ("thread", tr("Upper thread")),
            ("time", tr("Duration")),
        ):
            form.addRow(text, self._figures[name])
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.issues.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.issues.setIconSize(QSize(20, 20))
        self.issues.itemClicked.connect(self._issue_clicked)
        self.colours = QTreeWidget()
        self.colours.setHeaderLabels([tr("Thread"), tr("Stitches")])
        self.colours.setRootIsDecorated(False)
        self.colours.setUniformRowHeights(True)
        self.colours.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.colours.header().setStretchLastSection(False)
        self.colours.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.colours.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 8)
        layout.addLayout(form)
        layout.addWidget(self.issues, 2)
        layout.addWidget(heading(tr("Colour sequence")))
        layout.addWidget(self.colours, 3)
        session.plan_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        plan = self._session.plan
        stats = plan.stats
        empty = stats.stitches == 0
        texts = {
            "size": f"{number(stats.bounds.width)} x {number(stats.bounds.height)} mm",
            "stitches": integer(stats.stitches),
            "trims": integer(stats.trims + stats.colour_changes),
            "thread": tr("{length} m", length=number(stats.thread_length_m)),
            "time": duration(stats.minutes),
        }
        for name, label in self._figures.items():
            label.setText("-" if empty else texts[name])

        self.issues.clear()
        shown = [] if empty else self._session.issues
        for issue in shown:
            item = QListWidgetItem(icon(*_ICONS[issue.severity]), issue_text(issue))
            item.setData(Qt.ItemDataRole.UserRole, issue.position)
            if issue.position is not None:
                item.setToolTip(tr("Click to show the place"))
            self.issues.addItem(item)
        if not shown and not empty:
            self.issues.addItem(QListWidgetItem(icon("ok", "#2c8a4b"), tr("No problems found")))

        self.colours.clear()
        for index, block in enumerate(plan.colour_blocks, start=1):
            row = QTreeWidgetItem(self.colours)
            row.setText(0, f"{index}. {thread_label(block.thread)}")
            row.setIcon(0, swatch(block.thread.hex))
            row.setText(1, integer(block.stitches))
            row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _issue_clicked(self, item: QListWidgetItem) -> None:
        position = item.data(Qt.ItemDataRole.UserRole)
        if position is not None:
            self.place_chosen.emit(*position)
