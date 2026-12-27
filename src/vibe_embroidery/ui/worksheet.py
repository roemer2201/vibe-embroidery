"""The worksheet: what to do at the machine, step by step, for printing."""

from __future__ import annotations

import logging
from html import escape
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSizeF, Qt, QUrl
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QMessageBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from vibe_embroidery import APP_NAME
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import ShapeElement
from vibe_embroidery.core.files import safe_name, write_atomically
from vibe_embroidery.core.stitchplan import ColourBlock, Role, StitchPlan
from vibe_embroidery.formats.cutting import write_cutting_template
from vibe_embroidery.ui import names
from vibe_embroidery.ui.i18n import integer, number, tr
from vibe_embroidery.ui.info import duration
from vibe_embroidery.ui.renderer import render_image
from vibe_embroidery.ui.widgets import push_button, show_warning, thread_label

log = logging.getLogger(__name__)

_PICTURE = "design.png"


def worksheet_html(document: Document, plan: StitchPlan) -> str:
    """The content of the worksheet as HTML for ``QTextDocument``."""
    stats = plan.stats
    title = escape(document.name or tr("Untitled"))
    appliques = any(b.role is Role.PLACEMENT for b in plan.colour_blocks)
    facts = (
        (tr("Size"), f"{number(stats.bounds.width)} x {number(stats.bounds.height)} mm"),
        (tr("Hoop"), names.hoop_label(document.hoop_id)),
        (tr("Fabric"), tr(document.fabric.name)),
        (tr("Stitches"), integer(stats.stitches)),
        (tr("Upper thread"), tr("{length} m", length=number(stats.thread_length_m))),
        (tr("Duration"), duration(stats.minutes)),
    )
    figures = "".join(f"<tr><td>{escape(k)}:&nbsp;</td><td>{escape(v)}</td></tr>" for k, v in facts)
    warning = ""
    if appliques:
        text = tr(
            "This design contains appliques. The machine must stop at every colour change, "
            "so switch off single colour sewing."
        )
        warning = f'<p style="background-color:#fdf0d0;"><b>{escape(text)}</b></p>'
    rows = []
    patches = _patches(document, plan)
    for index, block in enumerate(plan.colour_blocks):
        rows.append(
            f'<tr><td align="right">{index + 1}</td>'
            f'<td bgcolor="{block.thread.hex}">&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</td>'
            f"<td>{escape(thread_label(block.thread))}</td>"
            f'<td align="right">{integer(block.stitches)}</td>'
            f"<td>{_action(block, patches.get(index))}</td></tr>"
        )
    header = "".join(
        f"<th align='left'>{escape(t)}</th>"
        for t in ("", "", tr("Thread"), tr("Stitches"), tr("What to do"))
    )
    return (
        f"<h2>{title}</h2>"
        f'<table cellspacing="0" cellpadding="6"><tr><td><img src="{_PICTURE}" width="270"></td>'
        f'<td valign="middle"><table cellpadding="2">{figures}</table></td></tr></table>'
        f"{warning}"
        f'<table cellspacing="0" cellpadding="5" border="1" width="100%" '
        f'style="border-collapse:collapse;"><thead><tr bgcolor="#eceff3">{header}</tr></thead>'
        f"{''.join(rows)}</table>"
    )


def _patches(document: Document, plan: StitchPlan) -> dict[int, ShapeElement]:
    """The fabric piece that belongs to each colour block."""
    elements = {e.id: e for e in document.elements if isinstance(e, ShapeElement)}
    result = {}
    for index, block in enumerate(plan.colour_blocks):
        element = elements.get(plan.steps[block.first_step].element_id)
        if element is not None and element.is_applique:
            result[index] = element
    return result


def _action(block: ColourBlock, piece: ShapeElement | None) -> str:
    """What has to be done after a colour block."""
    if piece is None or block.role not in (Role.PLACEMENT, Role.TACKDOWN):
        return ""
    colour = f'<span style="background-color:{piece.patch};">&nbsp;&nbsp;&nbsp;&nbsp;</span>'
    size = f"{number(piece.bounds.width, 0)} x {number(piece.bounds.height, 0)} mm"
    if block.role is Role.PLACEMENT:
        text = tr(
            "Stop. Lay fabric {name} on the line so that it is completely covered (shape: {size}).",
            name=tr(piece.name),
            size=size,
        )
    else:
        text = tr("Stop. Cut off the fabric close to the seam, without taking the work out.")
    return f"{colour} {escape(text)}"


def worksheet(document: Document, plan: StitchPlan) -> QTextDocument:
    """A document for printing or for saving as PDF."""
    result = QTextDocument()
    result.addResource(
        QTextDocument.ResourceType.ImageResource.value, QUrl(_PICTURE), _picture(document, plan)
    )
    result.setHtml(worksheet_html(document, plan))
    return result


def _picture(document: Document, plan: StitchPlan) -> QImage:
    """The design in the middle of a square, so that tall designs do not fill the page."""
    picture = render_image(plan, document, 6.0, background=document.background).scaled(
        1200, 1200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    if picture.height() <= picture.width():
        return picture
    square = QImage(picture.height(), picture.height(), QImage.Format.Format_RGB32)
    square.fill(document.background)
    painter = QPainter(square)
    painter.drawImage((square.width() - picture.width()) // 2, 0, picture)
    painter.end()
    return square


_MARGINS = QMarginsF(15, 15, 15, 15)  # millimetres
_DOTS_PER_INCH = 96.0  # of a text document without a device of its own


def print_sheet(document: QTextDocument, device: QPdfWriter | QPrinter) -> None:
    """Print on the whole area inside the margins.

    Qt would add another two centimetres on each side of a document without page size.
    """
    area = device.pageLayout().paintRect(QPageLayout.Unit.Inch)
    copy = document.clone()
    copy.setDocumentMargin(0)
    copy.setPageSize(QSizeF(area.width(), area.height()) * _DOTS_PER_INCH)
    copy.print_(device)


def save_pdf(document: QTextDocument, path: str) -> None:
    """Write a PDF file in A4 format."""
    # Printing into a file does not notice a full disk and leaves a damaged document.
    content = QBuffer()
    if not content.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(f"{path}: {content.errorString()}")
    writer = QPdfWriter(content)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(_MARGINS, QPageLayout.Unit.Millimeter)
    writer.setResolution(300)
    print_sheet(document, writer)
    del writer  # completes the document
    data = bytes(content.data().data())
    # QTextDocument.print_ has no success result. Never replace a worksheet with
    # an empty buffer or an unfinished PDF if the paint device failed.
    if not data.startswith(b"%PDF-") or not data[-32:].rstrip().endswith(b"%%EOF"):
        raise OSError(tr("The PDF for {path} is incomplete.", path=path))
    write_atomically(path, data)
    log.info("written %s", path)


def applique_pieces(document: Document) -> list[ShapeElement]:
    """All pieces of fabric in sewing order."""
    return [
        e for e in document.elements
        if isinstance(e, ShapeElement) and e.is_applique and e.visible
    ]  # fmt: skip


class WorksheetDialog(QDialog):
    """Shows the worksheet and offers to print or save it."""

    def __init__(
        self, document: Document, plan: StitchPlan, directory: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Worksheet"))
        self._document = document
        self._directory = Path(directory)
        self.sheet = worksheet(document, plan)
        view = QTextBrowser()
        view.setDocument(self.sheet)
        view.setStyleSheet("background: white; color: black;")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        for text, handler in (
            (tr("Print..."), self._print),
            (tr("Save as PDF..."), self._save_pdf),
        ):
            button = push_button(text)
            button.clicked.connect(handler)
            buttons.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
        if applique_pieces(document):
            button = push_button(tr("Cutting template..."))
            button.clicked.connect(self._save_template)
            buttons.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
        layout = QVBoxLayout(self)
        layout.addWidget(view)
        layout.addWidget(buttons)
        self.resize(760, 820)

    def _file_name(self, suffix: str) -> str:
        return str(self._directory / (safe_name(self._document.name, tr("Untitled")) + suffix))

    def _print(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageMargins(_MARGINS, QPageLayout.Unit.Millimeter)
        dialog = QPrintDialog(printer, self)
        if dialog.exec():
            print_sheet(self.sheet, printer)

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save as PDF"), self._file_name(".pdf"), "PDF (*.pdf)"
        )
        if path:
            try:
                save_pdf(self.sheet, path if path.lower().endswith(".pdf") else path + ".pdf")
            except OSError as error:
                show_warning(self, tr("The file could not be saved.") + f"\n\n{error}")

    def _save_template(self) -> None:
        save_template(self._document, self._file_name("-template.svg"), self)


def save_template(document: Document, proposal: str, parent: QWidget) -> None:
    """Ask for a file name and write the outlines of all fabric pieces in original size."""
    button = QMessageBox.StandardButton
    answer = QMessageBox.question(
        parent,
        APP_NAME,
        tr(
            "Mirror the shapes? This is needed if you draw them on the paper side of "
            "iron-on adhesive."
        ),
        button.Yes | button.No | button.Cancel,
        button.No,
    )
    if answer == button.Cancel:
        return
    path, _ = QFileDialog.getSaveFileName(
        parent, tr("Save cutting template"), proposal, "SVG (*.svg)"
    )
    if not path:
        return
    target = path if path.lower().endswith(".svg") else path + ".svg"
    try:
        write_cutting_template(applique_pieces(document), target, answer == button.Yes)
    except OSError as error:
        show_warning(parent, tr("The file could not be saved.") + f"\n\n{error}")
