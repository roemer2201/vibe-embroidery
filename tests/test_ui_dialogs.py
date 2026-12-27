"""Dialogs: pictures, monograms, export, worksheet, settings, overview."""

import errno
import re
from dataclasses import replace

import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QBuffer, QRect, QSize
from PySide6.QtWidgets import QMessageBox

from ui_helpers import BLACK, BLUE, RED, settle, square
from vibe_embroidery.core import files
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.drives import Drive, _linux_drives, machine_folder
from vibe_embroidery.core.elements import CoverStitch, StitchType, translation
from vibe_embroidery.core.hoops import get_hoop
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats import WriteOptions, read_design, write_design
from vibe_embroidery.imaging.graphics import Use
from vibe_embroidery.imaging.lineart import LineStyle
from vibe_embroidery.lettering.frames import FrameShape
from vibe_embroidery.lettering.monogram import Layout, LetterStyle, MonogramSpec, spec_from_recipe
from vibe_embroidery.ui import browser, export_dialog, image_dialog, main_window
from vibe_embroidery.ui.browser import BrowserDialog, embroidery_files
from vibe_embroidery.ui.export_dialog import ExportDialog
from vibe_embroidery.ui.image_dialog import ImageDialog
from vibe_embroidery.ui.monogram_dialog import MonogramDialog, current_spec, default_spec
from vibe_embroidery.ui.settings_dialog import SettingsDialog
from vibe_embroidery.ui.worksheet import WorksheetDialog, save_pdf, worksheet, worksheet_html

Button = QMessageBox.StandardButton


def ready(qtbot, dialog):
    qtbot.waitUntil(lambda: not dialog.busy, timeout=30000)


@pytest.fixture
def logo(tmp_path):
    """A red disc with a small blue square on white, with wide margins."""
    image = Image.new("RGB", (600, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((150, 100, 450, 400), fill=(214, 30, 40))
    draw.rectangle((270, 220, 330, 280), fill=(20, 50, 160))
    image.save(tmp_path / "logo.png")
    return tmp_path / "logo.png"


@pytest.fixture
def drawing(tmp_path):
    image = Image.new("L", (600, 600), 255)
    draw = ImageDraw.Draw(image)
    draw.ellipse((100, 100, 500, 500), outline=0, width=5)
    draw.line((100, 300, 500, 300), fill=0, width=5)
    image.save(tmp_path / "drawing.png")
    return tmp_path / "drawing.png"


# Pictures ----------------------------------------------------------------------


def test_picture_becomes_embroidery(qtbot, dialogs, logo):
    dialog = ImageDialog(logo, Document())
    qtbot.addWidget(dialog)
    assert dialog.mode_areas.isChecked()
    ready(qtbot, dialog)
    assert dialog.width_field.value() == pytest.approx(120, abs=1.0)
    uses = [row.use.value for row in dialog._rows]
    assert uses.count(Use.SKIP) == 1
    assert uses.count(Use.EMBROIDER) == 2
    dialog.accept()
    assert dialog.result()
    assert {e.settings.stitch_type for e in dialog.elements} <= {StitchType.FILL, StitchType.SATIN}
    bounds = Document().add(dialog.elements).bounds_of()
    assert bounds.width == pytest.approx(120, abs=1.5)


def test_picture_becomes_applique(qtbot, dialogs, logo):
    dialog = ImageDialog(logo, Document())
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    dialog.kind_applique.setChecked(True)
    dialog.cover.set_value(CoverStitch.ZIGZAG)
    dialog._soon()
    assert dialog.applique_box.isVisibleTo(dialog)
    ready(qtbot, dialog)
    dialog.accept()
    pieces = [e for e in dialog.elements if e.is_applique]
    assert len(pieces) == 2  # disc and square are both large enough
    assert pieces[0].patch.startswith("#d6")
    assert all(p.settings.cover is CoverStitch.ZIGZAG for p in pieces)


def test_decisions_survive_a_new_size(qtbot, dialogs, logo):
    dialog = ImageDialog(logo, Document())
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    row = next(r for r in dialog._rows if r.use.value is Use.EMBROIDER)
    row.thread_button.set_thread(BLACK)
    dialog._decide()
    dialog.width_field.setValue(60)
    ready(qtbot, dialog)
    assert dialog.height_field.value() == pytest.approx(60, abs=1)
    assert any(r.thread_button.thread_colour == BLACK for r in dialog._rows)
    dialog.crop.setChecked(False)
    ready(qtbot, dialog)
    assert dialog.height_field.value() == pytest.approx(50, abs=0.1)


def test_white_detail_does_not_turn_the_background_into_stitches(qtbot, dialogs, tmp_path):
    image = Image.new("RGB", (200, 200), "white")
    pen = ImageDraw.Draw(image)
    pen.ellipse((20, 20, 180, 180), fill="red")
    pen.ellipse((75, 75, 125, 125), fill="white")
    path = tmp_path / "ring.png"
    image.save(path)
    dialog = ImageDialog(path, Document())
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    inside = next(
        r for r in dialog._rows if r.area.rgb == (255, 255, 255) and r.area.use is Use.EMBROIDER
    )
    inside.thread_button.set_thread(BLUE)
    dialog._decide()
    dialog.width_field.setValue(60)
    ready(qtbot, dialog)
    background = next(r for r in dialog._rows if r.area.use is Use.SKIP)
    assert background.use.value is Use.SKIP
    assert background.thread_button.thread_colour != BLUE
    assert any(r.thread_button.thread_colour == BLUE for r in dialog._rows)
    dialog.reject()


def test_line_drawing_is_recognised(qtbot, dialogs, drawing):
    dialog = ImageDialog(drawing, Document())
    qtbot.addWidget(dialog)
    assert dialog.mode_lines.isChecked()
    ready(qtbot, dialog)
    assert {e.settings.stitch_type for e in dialog.preview.result.elements} == {StitchType.RUN}
    dialog.line_style.set_value(LineStyle.SATIN)
    dialog._line_style_changed()
    assert dialog._line_form.isRowVisible(dialog.line_width)
    ready(qtbot, dialog)
    assert {e.settings.stitch_type for e in dialog.preview.result.elements} == {StitchType.SATIN}
    dialog.reject()


def test_leaving_out_everything_cannot_be_accepted(qtbot, dialogs, logo):
    dialog = ImageDialog(logo, Document())
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    for row in dialog._rows:
        row.use.set_value(Use.SKIP)
    dialog._decide()
    ready(qtbot, dialog)
    assert not dialog.ok_button.isEnabled()
    dialog.reject()


def test_failed_retrace_cannot_insert_the_previous_preview(qtbot, dialogs, drawing, monkeypatch):
    dialog = ImageDialog(drawing, Document())
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    assert dialog.ok_button.isEnabled()

    def fail(*_):
        raise ValueError("tracing failed")

    with monkeypatch.context() as patch:
        patch.setattr(image_dialog, "trace_lines", fail)
        dialog._trace()
        ready(qtbot, dialog)
    assert not dialog.ok_button.isEnabled()
    assert "tracing failed" in dialog.figures.text()
    dialog.accept()
    assert not dialog.result()
    dialog._trace()
    ready(qtbot, dialog)
    assert dialog.ok_button.isEnabled()
    dialog.reject()


def test_unreadable_picture(window, dialogs, tmp_path):
    (tmp_path / "bad.png").write_bytes(b"no picture")
    assert not window.open_file(tmp_path / "bad.png")
    assert "bad.png" in dialogs.messages[0]


def test_window_inserts_the_converted_picture(window, qtbot, logo, monkeypatch):
    def accept(dialog):
        ready(qtbot, dialog)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(main_window.ImageDialog, "exec", accept)
    assert window.open_file(logo)
    settle(qtbot, window)
    assert window.session.document.name == "logo"
    assert len(window.session.selection) == len(window.session.document.elements)


# Monograms ---------------------------------------------------------------------


def test_monogram_dialog(qtbot, dialogs):
    dialog = MonogramDialog(default_spec(Document()), Document(), True)
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    assert dialog.ok_button.isEnabled()
    dialog.layout_choice.set_value(Layout.ROUND)
    dialog.text.setText("AB")
    ready(qtbot, dialog)
    assert not dialog.ok_button.isEnabled()
    assert "three letters" in dialog.preview.error
    dialog.text.setText("ABD")
    dialog.style_choice.set_value(LetterStyle.APPLIQUE)
    dialog._changed()
    assert dialog._look_form.isRowVisible(dialog.patch)
    ready(qtbot, dialog)
    dialog.accept()
    assert dialog.spec.layout is Layout.ROUND
    assert sum(e.is_applique for e in dialog.elements) == 3


def test_unchanged_letters_keep_their_stitches(qtbot, dialogs):
    dialog = MonogramDialog(MonogramSpec("AB", Layout.LINE), Document(), True)
    qtbot.addWidget(dialog)
    ready(qtbot, dialog)
    before = dialog.preview.result.elements[0].id
    dialog.frame.set_value(FrameShape.HEART)
    dialog._changed()
    ready(qtbot, dialog)
    after = dialog.preview.result.elements
    assert after[0].id == before
    assert len(after) == 2
    dialog.reject()


def test_monogram_can_be_edited_later(window, qtbot, monkeypatch):
    texts = iter(["ABC", "XYZ"])

    def accept(dialog):
        dialog.text.setText(next(texts))
        ready(qtbot, dialog)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(main_window.MonogramDialog, "exec", accept)
    window.create_monogram()
    session = window.session
    (group,) = session.document.groups.values()
    assert group.name == "ABC"
    # Move it, change a colour and add something behind it.
    session.edit("move", lambda d: d.transform(session.selection, translation(20, -10)))
    letters = [e.id for e in session.document.elements if e.name != "Frame"]
    session.edit("colour", lambda d: d.recolour(letters, RED))
    window.add_elements([square()], "other", "add")
    window.edit_monogram(group.id)
    document = session.document
    changed = document.groups[group.id]
    assert changed.name == "XYZ"
    assert spec_from_recipe(changed.recipe).text == "XYZ"
    members = document.group_members(group.id)
    assert members[0].name == "X"
    assert members[0].thread == RED
    assert document.elements[-1].name == "square"  # the order is kept
    centre = document.bounds_of([e.id for e in members]).centre
    assert centre == pytest.approx((20, -10), abs=0.5)


def test_current_threads_win_over_the_recipe():
    spec = MonogramSpec("AB", Layout.LINE, threads=(BLUE,), frame_thread=BLUE)
    parts = [square(name="A", thread=RED), square(name="B", thread=BLACK), square(name="Frame")]
    spec = current_spec(spec, parts)
    assert spec.threads == (RED, BLACK)
    assert spec.frame_thread == RED


# Export ------------------------------------------------------------------------


def make_export(qtbot, elements, config, hoop="SQ20b"):
    document = Document(name="Gr\u00fc\u00dfe", hoop_id=hoop).add(elements)
    dialog = ExportDialog(document, Planner().plan(document), [], config)
    qtbot.addWidget(dialog)
    return dialog


@pytest.mark.parametrize("extension", ["jef", "dst"])
def test_export_writes_a_readable_file(qtbot, dialogs, tmp_path, extension):
    config = Config(last_directory=str(tmp_path))
    dialog = make_export(qtbot, [square(30, 20)], config)
    (dialog.dst if extension == "dst" else dialog.jef).setChecked(True)
    assert dialog.path == tmp_path / f"Gruesse.{extension}"
    dialog.accept()
    design = read_design(dialog.written)
    assert design.plan.bounds.centre == pytest.approx((0, 0), abs=0.1)
    assert config.last_export_format == extension


def test_export_asks_before_replacing(qtbot, dialogs, tmp_path):
    dialog = make_export(qtbot, [square()], Config(last_directory=str(tmp_path)))
    dialog.path.write_bytes(b"precious")
    dialogs.question = Button.No
    dialog.accept()
    assert dialog.path.read_bytes() == b"precious"
    dialogs.question = Button.Yes
    dialog.accept()
    assert dialog.path.stat().st_size > 1000


def test_export_to_a_usb_stick(qtbot, dialogs, tmp_path, monkeypatch):
    (tmp_path / "emb").mkdir()
    monkeypatch.setattr(export_dialog, "removable_drives", lambda: [Drive(tmp_path, "STICK")])
    dialog = make_export(qtbot, [square()], Config(last_directory="/elsewhere"))
    assert "STICK" in dialog.place.currentText()
    dialog.accept()
    assert dialog.written == tmp_path / "emb" / "Embf" / "Gruesse.jef"
    assert "Eject" in dialog.message
    assert dialog.written.exists()


def test_export_does_not_save_locally_after_usb_removal(qtbot, dialogs, tmp_path, monkeypatch):
    drives = [Drive(tmp_path, "STICK")]
    monkeypatch.setattr(export_dialog, "removable_drives", lambda: drives)
    dialog = make_export(qtbot, [square()], Config())
    drives.clear()  # the mount directory still exists
    dialog.accept()
    assert dialog.written is None
    assert not (tmp_path / "EMB").exists()
    assert "USB stick" in dialogs.messages[0]


def test_hoop_code_is_explained_and_learned(qtbot, dialogs, tmp_path):
    tall = [square(0, -150), square(0, 150)]
    config = Config(last_directory=str(tmp_path))
    dialog = make_export(qtbot, tall, config, "RE36b")
    assert "not publicly documented" in dialog.hoop_note.text()
    assert dialog.learn.isVisibleTo(dialog)
    # A file from another program that names the hoop with code 29.
    sample = tmp_path / "from_shop.jef"
    write_design(dialog._plan, sample, WriteOptions(hoop_code=29))
    dialogs.open, dialogs.question = sample, Button.Yes
    dialog.learn.click()
    assert config.hoop_codes == {"RE36b": 29}
    assert "29" in dialog.hoop_note.text()
    dialog.accept()
    assert read_design(dialog.written).info.hoop_code == 29


def test_export_warns_about_a_position_outside_of_the_hoop(qtbot, dialogs):
    dialog = make_export(qtbot, [square(95, 0)], Config())
    assert not dialog.outside.isVisibleTo(dialog)
    dialog.centre.setChecked(False)
    assert dialog.outside.isVisibleTo(dialog)


def test_jef_hoop_note_follows_centring(qtbot, dialogs):
    dialog = make_export(qtbot, [square(0, -160)], Config(), "RE36b")
    assert "large enough" in dialog.hoop_note.text()
    dialog.centre.setChecked(False)
    assert "large enough" not in dialog.hoop_note.text()
    assert "not publicly documented" in dialog.hoop_note.text()


def test_known_hoop_needs_no_explanation(qtbot, dialogs):
    dialog = make_export(qtbot, [square(0, -110), square(0, 110)], Config(), "RE28b")
    assert "is made for the hoop RE28b" in dialog.hoop_note.text()
    assert not dialog.learn.isVisibleTo(dialog)


def test_hoop_code_is_read_from_a_file_saved_by_the_machine(qtbot, dialogs, editable_jef):
    dialog = make_export(qtbot, [square(0, -150), square(0, 150)], Config(), "RE36b")
    dialogs.open, dialogs.question = editable_jef, Button.Yes
    dialog.learn.click()
    assert dialog._config.hoop_codes == {"RE36b": 42}


def test_exported_placeholder_is_not_learned_as_a_real_code(qtbot, dialogs, tmp_path):
    dialog = make_export(qtbot, [square(0, -150), square(0, 150)], Config(), "RE36b")
    dialogs.open = tmp_path / "unknown.jef"
    write_design(dialog._plan, dialogs.open, dialog.options())
    assert read_design(dialogs.open).info.hoop_code == 65535
    dialogs.question = Button.Yes
    dialog.learn.click()
    assert "placeholder" in dialogs.messages[0]
    assert not dialog._config.hoop_codes
    assert "not publicly documented" in dialog.hoop_note.text()


def test_small_design_in_a_large_hoop(qtbot, dialogs):
    dialog = make_export(qtbot, [square()], Config(), "RE36b")
    assert "large enough" in dialog.hoop_note.text()


def test_window_exports(window, qtbot, dialogs, monkeypatch, tmp_path):
    window.add_elements([square()], "thing", "add")
    settle(qtbot, window)

    def accept(dialog):
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(main_window.ExportDialog, "exec", accept)
    window.export()
    assert (tmp_path / "thing.jef").exists()
    assert "Saved and checked" in window.statusBar().currentMessage()


def test_drives_from_the_mount_table(tmp_path):
    table = tmp_path / "mounts"
    table.write_text(
        "/dev/sda1 / ext4 rw 0 0\n"
        "/dev/sdb1 /media/me/MY\\040STICK vfat rw 0 0\n"
        "/dev/sdc1 /run/media/me/CARD vfat rw 0 0\n"
        "/dev/sdd1 /media/me/Gr\u00fc\u00dfe\\040Stick vfat rw 0 0\n"
        "broken\n",
        encoding="utf-8",
    )
    assert [d.label for d in _linux_drives(table)] == ["CARD", "Gr\u00fc\u00dfe Stick", "MY STICK"]
    assert _linux_drives(tmp_path / "missing") == []


def test_machine_folder_reuses_other_spellings(tmp_path):
    assert machine_folder(tmp_path) == tmp_path / "EMB" / "Embf"
    (tmp_path / "Emb" / "EMBF").mkdir(parents=True)
    assert machine_folder(tmp_path, create=True) == tmp_path / "Emb" / "EMBF"


# Worksheet ---------------------------------------------------------------------


def test_worksheet_lists_the_steps(qtbot, dialogs, tmp_path):
    document = Document(name="A & B").add([square(size=60, kind=StitchType.APPLIQUE, name="Red")])
    plan = Planner().plan(document)
    html = worksheet_html(document, plan)
    assert "A &amp; B" in html
    actions = re.findall(r"Stop\. (\w+)", html)
    assert actions == ["Lay", "Cut"]
    assert "single colour sewing" in html
    dialog = WorksheetDialog(document, plan, str(tmp_path))
    qtbot.addWidget(dialog)
    save_pdf(dialog.sheet, str(tmp_path / "sheet.pdf"))
    content = (tmp_path / "sheet.pdf").read_bytes()
    assert content.startswith(b"%PDF")
    assert len(content) > 5000
    dialogs.question, dialogs.save = Button.Yes, tmp_path / "template"
    dialog._save_template()
    assert "<svg" in (tmp_path / "template.svg").read_text(encoding="utf-8")


def test_worksheet_uses_the_whole_page(dialogs, tmp_path):
    """Four pieces of fabric need twelve rows, which fit on one page with the picture."""
    pieces = [
        square(x, y, size=40, thread=t, kind=StitchType.APPLIQUE, name="Red")
        for x, y, t in ((-30, -30, RED), (30, -30, BLUE), (-30, 30, BLACK), (30, 30, RED))
    ]
    document = Document(name="x").add(pieces)
    save_pdf(worksheet(document, Planner().plan(document)), str(tmp_path / "sheet.pdf"))
    content = (tmp_path / "sheet.pdf").read_bytes()
    assert len(re.findall(rb"/Type\s*/Page\b", content)) == 1


def test_pdf_export_reports_missing_folder(qtbot, dialogs, tmp_path):
    document = Document(name="x").add([square()])
    dialog = WorksheetDialog(document, Planner().plan(document), str(tmp_path))
    qtbot.addWidget(dialog)
    dialogs.save = tmp_path / "missing" / "sheet.pdf"
    dialog._save_pdf()
    assert "could not be saved" in dialogs.messages[0]
    assert "sheet.pdf" in dialogs.messages[0]
    assert not dialogs.save.exists()


@pytest.mark.parametrize("partial", [b"", b"%PDF-1.4\ntruncated"])
def test_failed_pdf_rendering_keeps_the_old_file(dialogs, tmp_path, monkeypatch, partial):
    document = Document().add([square()])
    sheet = worksheet(document, Planner().plan(document))
    path = tmp_path / "sheet.pdf"
    path.write_bytes(b"old")

    buffer = QBuffer()
    monkeypatch.setattr("vibe_embroidery.ui.worksheet.QBuffer", lambda: buffer)
    monkeypatch.setattr(
        "vibe_embroidery.ui.worksheet.print_sheet", lambda *_: buffer.write(partial)
    )
    with pytest.raises(OSError, match=r"sheet\.pdf"):
        save_pdf(sheet, str(path))
    assert path.read_bytes() == b"old"


def test_pdf_export_reports_a_full_disk(qtbot, dialogs, tmp_path, monkeypatch):
    document = Document(name="x").add([square()])
    dialog = WorksheetDialog(document, Planner().plan(document), str(tmp_path))
    qtbot.addWidget(dialog)
    dialogs.save = tmp_path / "sheet.pdf"
    dialogs.save.write_bytes(b"old")

    def full(_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(files.os, "fsync", full)
    dialog._save_pdf()
    assert "No space left" in dialogs.messages[0]
    assert dialogs.save.read_bytes() == b"old"


def test_worksheet_for_fabric_that_is_cut_already(dialogs):
    piece = square(size=60, kind=StitchType.APPLIQUE, name="Red")
    piece = replace(piece, settings=replace(piece.settings, trim_in_place=False))
    document = Document(name="x").add([piece])
    html = worksheet_html(document, Planner().plan(document))
    assert re.findall(r"Stop\. (\w+)", html) == ["Lay"]


def test_worksheet_without_appliques(dialogs):
    document = Document(name="plain").add([square()])
    html = worksheet_html(document, Planner().plan(document))
    assert "Stop." not in html
    assert "single colour" not in html


# Settings and overview ---------------------------------------------------------


def test_settings(qtbot, dialogs):
    config = Config(hoop_codes={"RE28b": 29})
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    rows = [dialog.codes.topLevelItem(i) for i in range(dialog.codes.topLevelItemCount())]
    row = next(r for r in rows if r.data(0, 256) == "RE28b")
    assert (row.text(1), row.text(2)) == ("29", "read from a file")
    dialog.codes.setCurrentItem(row)
    dialog.forget.click()
    assert config.hoop_codes == {}
    dialog.theme.set_value("dark")
    dialog.hoop.set_value("RE36b")
    dialog.accept()
    assert (config.theme, config.hoop_id) == ("dark", "RE36b")
    assert get_hoop(config.hoop_id).height == 360


def test_cancelling_settings_restores_hoop_codes(qtbot, dialogs):
    config = Config(hoop_codes={"RE28b": 29})
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    dialog._fill_codes("RE28b")
    dialog.forget.click()
    dialog.reject()
    assert config.hoop_codes == {"RE28b": 29}


def test_overview_of_a_folder(qtbot, dialogs, sample_plan, editable_jef, tmp_path):
    write_design(sample_plan, tmp_path / "b.jef")
    write_design(sample_plan, tmp_path / "A.dst")
    (tmp_path / "broken.jef").write_bytes(b"x")
    (tmp_path / "text.txt").write_text("no design")
    (tmp_path / "sub").mkdir()
    write_design(sample_plan, tmp_path / "sub" / "c.jef")
    names = [p.name for p in embroidery_files(tmp_path, False)]
    assert names == ["A.dst", "b.jef", "broken.jef", "editable.JEF+"]
    assert len(embroidery_files(tmp_path, True)) == 5
    dialog = BrowserDialog(tmp_path)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: "stitches" in dialog.list.item(1).toolTip(), timeout=10000)
    qtbot.waitUntil(lambda: "JEF file" in dialog.list.item(2).toolTip(), timeout=10000)
    picture = dialog.list.item(0).icon().pixmap(QSize(150, 150)).toImage()
    colours = {
        picture.pixelColor(x, y).name()
        for x in range(0, picture.width(), 5)
        for y in range(0, picture.height(), 5)
    }
    assert len(colours) > 5
    dialog.list.setCurrentRow(1)
    assert "stitches" in dialog.details.text()
    dialog.accept()
    assert dialog.chosen == tmp_path / "b.jef"


def test_overview_of_a_missing_folder(tmp_path):
    assert embroidery_files(tmp_path / "gone", False) == []
    assert embroidery_files(tmp_path / "gone", True) == []


def test_overview_is_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, "_MOST", 3)
    for number in range(6):
        (tmp_path / f"{number}.jef").write_bytes(b"")
    assert len(embroidery_files(tmp_path, False)) == 3


def test_all_dialogs_fit_on_a_small_screen(qtbot, dialogs, logo):
    screen = QRect(0, 0, 1280, 768)
    document = Document(name="x").add([square()])
    plan = Planner().plan(document)
    for dialog in (
        SettingsDialog(Config()),
        ExportDialog(document, plan, [], Config()),
        MonogramDialog(default_spec(document), document, True),
        ImageDialog(logo, document),
    ):
        qtbot.addWidget(dialog)
        size = dialog.minimumSizeHint().expandedTo(dialog.minimumSize())
        assert size.width() <= screen.width()
        assert size.height() <= screen.height()
        dialog.done(0)
