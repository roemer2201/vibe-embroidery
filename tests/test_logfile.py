"""The log: content, limits, faults and the window that shows it."""

import errno
import faulthandler
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QtMsgType
from PySide6.QtGui import QDesktopServices, QGuiApplication

from vibe_embroidery.core import logfile
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document
from vibe_embroidery.core.logfile import current_log, log_dir, log_files, start_logging
from vibe_embroidery.formats import WriteOptions, write_design
from vibe_embroidery.lettering.fonts import bundled_fonts
from vibe_embroidery.lettering.monogram import MonogramSpec
from vibe_embroidery.ui import app, log_dialog
from vibe_embroidery.ui.log_dialog import LogDialog
from vibe_embroidery.ui.monogram_dialog import MonogramDialog


@pytest.fixture
def own_logging(monkeypatch):
    """Restore everything that start_logging() changes for the whole process."""
    # pytest reports crashes itself, a test of its own covers them.
    monkeypatch.setattr(faulthandler, "enable", lambda *_: None)
    monkeypatch.setattr(faulthandler, "disable", lambda: None)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    root, own = logging.getLogger(), logging.getLogger("vibe_embroidery")
    handlers, levels = list(root.handlers), (root.level, own.level)
    yield
    for handler in [h for h in root.handlers if h not in handlers]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(levels[0])
    own.setLevel(levels[1])
    logging.captureWarnings(False)


def run(code, folder):
    """Run code in a process of its own. Returns its status and the text of its log."""
    environment = {
        **os.environ, "VIBE_EMBROIDERY_CONFIG_DIR": str(folder), "QT_QPA_PLATFORM": "offscreen"
    }  # fmt: skip
    result = subprocess.run(
        [sys.executable, "-c", code], env=environment, capture_output=True, timeout=100, check=False
    )
    (file,) = (folder / "logs").glob("*.log")
    return result.returncode, file.read_text(encoding="utf-8")


# File -------------------------------------------------------------------------


def test_log_lies_next_to_the_settings(own_logging):
    path = start_logging()
    assert path.parent == Config.path().parent / "logs"
    logging.getLogger("vibe_embroidery.test").debug("a detail, Gr\u00fc\u00dfe")
    logging.getLogger("other_library").info("chatter")
    text = path.read_text(encoding="utf-8")
    assert "DEBUG    vibe_embroidery.test: a detail, Gr\u00fc\u00dfe" in text
    assert "chatter" not in text
    assert current_log() == path


def test_unexpected_errors_are_recorded(own_logging):
    path = start_logging()
    try:
        raise RuntimeError("in the main thread")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    thread = threading.Thread(target=lambda: int("no number"))
    thread.start()
    thread.join()
    text = path.read_text(encoding="utf-8")
    assert text.count("CRITICAL") == 2
    assert "RuntimeError: in the main thread" in text
    assert "ValueError: invalid literal" in text


def test_crash_of_native_code_leaves_a_trace(tmp_path):
    status, text = run(
        "import faulthandler; from vibe_embroidery.core.logfile import start_logging; "
        "start_logging(); faulthandler._sigsegv()",
        tmp_path,
    )
    assert status != 0
    assert "most recent call first" in text


def test_only_the_last_starts_are_kept(own_logging):
    log_dir().mkdir(parents=True)
    for day in range(1, 16):
        (log_dir() / f"2026-01-{day:02}_10-00-00_7.log").write_text("x")
        (log_dir() / f"2026-01-{day:02}_10-00-00_7.log.1").write_text("x")
    path = start_logging()
    assert len(log_files()) == 10
    assert log_files()[0] == path
    assert log_files()[-1].name.startswith("2026-01-07")
    assert len(list(log_dir().iterdir())) == 10 + 9


def test_log_cleanup_only_manages_files_of_the_application(own_logging, monkeypatch):
    log_dir().mkdir(parents=True)
    other = log_dir() / "00-other.log"
    other.write_text("unrelated")
    (log_dir() / "2025-12-24_09-30-10_42.log").mkdir()
    monkeypatch.setattr(logfile, "_KEPT", 1)
    path = start_logging()
    assert other.read_text() == "unrelated"
    assert log_files() == [path]


def test_a_second_start_keeps_the_log_of_a_running_window(own_logging):
    active = start_logging()
    backup = active.with_suffix(".log.1")
    backup.write_text("before rotation")
    # A separate process sees this window as older than its retention limit.
    code = (
        "from vibe_embroidery.core import logfile; "
        "logfile._KEPT = 1; "
        "logfile.time.strftime = lambda *a: '2099-12-31_23-59-59'; "
        "assert logfile.start_logging()"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)
    logging.getLogger("vibe_embroidery").info("still here")
    assert active.exists() and "still here" in active.read_text(encoding="utf-8")
    assert backup.read_text() == "before rotation"


@pytest.mark.skipif(os.name != "posix", reason="Windows needs no locks")
@pytest.mark.parametrize("code", [errno.ENOLCK, errno.EIO, errno.EACCES])
def test_lock_failure_does_not_remove_a_live_log(own_logging, code):
    active = start_logging()
    backup = active.with_suffix(".log.1")
    backup.write_text("before rotation")
    # A second instance cannot obtain a lock, or cannot tell why it failed.
    script = (
        "from vibe_embroidery.core import logfile\n"
        "def unavailable(*args):\n"
        f"    raise OSError({code}, 'lock failed')\n"
        "logfile.fcntl.flock = unavailable\n"
        "logfile._KEPT = 1\n"
        "logfile.time.strftime = lambda *a: '2099-12-31_23-59-59'\n"
        "assert logfile.start_logging()\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
    logging.getLogger("vibe_embroidery").info("still here")
    assert active.exists() and "still here" in active.read_text(encoding="utf-8")
    assert backup.read_text() == "before rotation"


def test_reused_process_id_starts_a_separate_log(own_logging, monkeypatch):
    monkeypatch.setattr(logfile.time, "strftime", lambda *_: "2026-12-25_12-34-56")
    log_dir().mkdir(parents=True)
    previous = log_dir() / f"2026-12-25_12-34-56_{os.getpid()}.log"
    previous.write_text("previous start")
    current = start_logging()
    logging.getLogger("vibe_embroidery").info("new start")
    assert previous.read_text() == "previous start"
    assert current != previous and "new start" in current.read_text(encoding="utf-8")
    assert set(log_files()) == {previous, current}


@pytest.mark.skipif(os.name != "posix", reason="Unix permissions")
def test_new_logs_are_private_even_with_a_shared_umask(own_logging, monkeypatch):
    monkeypatch.setattr(logfile, "_MOST_BYTES", 200)
    old = os.umask(0o022)
    try:
        path = start_logging()
        for number in range(10):
            logging.getLogger("vibe_embroidery").debug("entry %s", number)
    finally:
        os.umask(old)
    for file in (path.parent, path, path.with_suffix(".log.1")):
        assert file.stat().st_mode & 0o077 == 0


@pytest.mark.skipif(os.name != "posix", reason="Windows needs no locks")
@pytest.mark.parametrize("code", [errno.ENOSYS, errno.ENOLCK])
def test_file_systems_without_locks_get_a_log_as_well(own_logging, monkeypatch, code):
    def flock(*_):  # as on Lustre with "noflock", or on NFS without a lock service
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(logfile.fcntl, "flock", flock)
    monkeypatch.setattr(logfile, "_KEPT", 2)
    log_dir().mkdir(parents=True)
    # Avoid real system PIDs on runners where the lock fallback checks the process.
    for day in (1, 2, 3):
        (log_dir() / f"2026-01-0{day}_10-00-00_99999999.log").write_text("x")
    path = start_logging()
    logging.getLogger("vibe_embroidery").info("still recorded")
    assert "still recorded" in path.read_text(encoding="utf-8")
    assert [p.name for p in log_files()] == [path.name, "2026-01-03_10-00-00_99999999.log"]


def test_repeated_setup_does_not_duplicate_messages(own_logging):
    path = start_logging()
    assert start_logging() == path
    logging.getLogger("vibe_embroidery").warning("only once")
    assert path.read_text(encoding="utf-8").count("only once") == 1


def test_log_has_a_limited_size(own_logging, monkeypatch):
    monkeypatch.setattr(logfile, "_MOST_BYTES", 5000)
    path = start_logging()
    for number in range(500):
        logging.getLogger("vibe_embroidery").debug("entry %d", number)
    sizes = [p.stat().st_size for p in log_dir().iterdir()]
    assert len(sizes) == 2
    assert max(sizes) <= 5000
    assert "entry 499" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("simulated", [False, True], ids=["system", "simulated"])
def test_log_goes_on_while_another_program_reads_it(own_logging, monkeypatch, simulated):
    monkeypatch.setattr(logfile, "_MOST_BYTES", 2000)
    path = start_logging()
    logger = logging.getLogger("vibe_embroidery")

    def refuse(*_args, **_options):
        raise PermissionError(errno.EACCES, "used by another process", str(path))

    with path.open("rb"), monkeypatch.context() as system:
        if simulated:  # Windows does this by itself
            system.setattr(os, "rename", refuse)
        for number in range(35):
            logger.info("entry %d.", number)
        if simulated or os.name == "nt":
            assert list(log_dir().iterdir()) == [path]  # it was really refused
    for number in range(35, 40):
        logger.info("entry %d.", number)
    text = "".join(p.read_text(encoding="utf-8") for p in log_dir().iterdir())
    assert [n for n in range(40) if f"entry {n}." not in text] == []
    assert path.stat().st_size <= 2000  # the limit holds again afterwards


def test_log_limit_counts_bytes_and_handles_one_long_message(own_logging, monkeypatch):
    monkeypatch.setattr(logfile, "_MOST_BYTES", 512)
    path = start_logging()
    logger = logging.getLogger("vibe_embroidery")
    for _ in range(2):
        logger.info("\u20ac" * 100)
    assert path.stat().st_size <= 512
    logger.info("message %s", "\u20ac" * 600)
    assert "message" in path.read_text(encoding="utf-8")
    assert max(p.stat().st_size for p in log_dir().iterdir()) <= 512


def test_application_works_without_a_writable_folder(own_logging, monkeypatch, tmp_path):
    (tmp_path / "file").write_text("no folder")
    monkeypatch.setenv("VIBE_EMBROIDERY_CONFIG_DIR", str(tmp_path / "file"))
    assert start_logging() is None
    assert current_log() is None
    assert log_files() == []


# Application ------------------------------------------------------------------


def test_start_and_end_are_recorded(tmp_path):
    picture = tmp_path / "window.png"
    status, text = run(
        f"from vibe_embroidery.ui.app import main; main(['--self-test', {str(picture)!r}])",
        tmp_path,
    )
    assert status == 0
    assert picture.exists()
    assert "INFO     vibe_embroidery.ui.app: Vibe Embroidery" in text
    assert "GEOS" in text
    assert "plan: " in text
    assert "end, status 0" in text


def test_messages_of_qt_are_recorded(caplog):
    app._log_qt_message(QtMsgType.QtCriticalMsg, None, "100 % broken")
    assert [(r.name, r.levelname, r.getMessage()) for r in caplog.records] == [
        ("qt", "ERROR", "100 % broken")
    ]


@pytest.mark.parametrize("original", [None, "/opt/lib"])
def test_other_programs_do_not_get_the_bundled_libraries(monkeypatch, original):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/usr/lib/vibe-embroidery/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", original or "")
    if original is None:
        monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")
    app._release_libraries()  # started from source: nothing to do
    assert os.environ["LD_LIBRARY_PATH"].endswith("_internal")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    app._release_libraries()
    assert os.environ.get("LD_LIBRARY_PATH") == original


def test_commands_and_messages_are_recorded(window, dialogs, caplog, tmp_path):
    caplog.set_level(logging.DEBUG, "vibe_embroidery")
    window.actions_by_name["fit_hoop"].trigger()
    window.actions_by_name["grid"].trigger()
    (tmp_path / "broken.jef").write_bytes(b"nonsense")
    window.open_file(tmp_path / "broken.jef")
    assert "command fit_hoop" in caplog.text
    assert "command grid: False" in caplog.text
    # The message is there as the user sees it, and with its cause.
    assert "message: The file broken.jef cannot be opened." in caplog.text
    assert "FormatError: not a JEF file" in caplog.text


def test_embedded_design_names_stay_out_of_log(window, sample_plan, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, "vibe_embroidery")
    path = tmp_path / "neutral.dst"
    write_design(sample_plan, path, WriteOptions(name="PrivateText"))
    assert window.open_file(path)
    assert "neutral.dst" in caplog.text
    assert "PrivateText" not in caplog.text


def test_texts_of_monograms_are_not_recorded(qtbot, dialogs, caplog):
    caplog.set_level(logging.DEBUG, "vibe_embroidery")
    spec = MonogramSpec("Q\u4e2dZ", font=bundled_fonts()[0].key)
    dialog = MonogramDialog(spec, Document(), True)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: bool(dialog.preview.error), timeout=10000)
    assert "\u4e2d" in dialog.preview.error
    assert "preview refused: the font has no characters for" in caplog.text
    assert "\u4e2d" not in caplog.text
    dialog.reject()


# Window -----------------------------------------------------------------------


@pytest.fixture
def old_logs():
    log_dir().mkdir(parents=True)
    for name, text in (("2026-12-24_18-02-44_1", "older"), ("2026-12-25_09-00-00_2", "latest")):
        (log_dir() / f"{name}.log").write_text(f"{text} start\nGr\u00fc\u00dfe\n", encoding="utf-8")


def test_log_window(qtbot, dialogs, old_logs, monkeypatch):
    dialog = LogDialog()
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText() == "latest start\nGr\u00fc\u00dfe\n"
    dialog.choice.setCurrentIndex(1)
    dialog.choice.activated.emit(1)
    assert "18:02:44" in dialog.choice.currentText()
    dialog.copy_button.click()
    assert QGuiApplication.clipboard().text() == "older start\nGr\u00fc\u00dfe\n"
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    dialog._open_folder()
    assert [Path(p) for p in opened] == [log_dir()]


def test_log_window_shows_the_end_of_a_long_log(qtbot, dialogs, old_logs, monkeypatch):
    monkeypatch.setattr(log_dialog, "_MOST", 10)
    dialog = LogDialog()
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText() == "[...]\nGr\u00fc\u00dfe\n"


def test_log_window_can_review_and_copy_both_parts(qtbot, dialogs, old_logs, monkeypatch):
    current, older = log_files()
    first = "first part before rotation\n"
    current.with_suffix(".log.1").write_text(first, encoding="utf-8")
    full = first + current.read_text(encoding="utf-8")
    monkeypatch.setattr(log_dialog, "_MOST", 10)
    dialog = LogDialog()
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText().startswith("[...]")
    dialog.copy_button.click()
    assert QGuiApplication.clipboard().text() == full
    assert dialog.show_all.isVisibleTo(dialog)
    dialog.show_all.click()
    assert dialog.text.toPlainText() == full
    assert not dialog.show_all.isVisibleTo(dialog)
    dialog._show(older)
    dialog.copy_button.click()
    assert QGuiApplication.clipboard().text() == older.read_text(encoding="utf-8")
    older.unlink()
    dialog._show(older)
    assert not dialog.copy_button.isEnabled()


def test_single_long_log_line_keeps_its_tail(qtbot, dialogs, old_logs, monkeypatch):
    log_files()[0].write_text("one very long message\n", encoding="utf-8")
    monkeypatch.setattr(log_dialog, "_MOST", 10)
    dialog = LogDialog()
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText().endswith("message\n")


def test_log_window_without_a_log(qtbot, dialogs):
    dialog = LogDialog()
    qtbot.addWidget(dialog)
    assert dialog.text.toPlainText() == "There is no log."
    assert not dialog.copy_button.isEnabled()


def test_log_is_in_the_help_menu(window, dialogs, monkeypatch):
    shown = []
    monkeypatch.setattr(LogDialog, "exec", lambda self: shown.append(self.windowTitle()))
    action = window.actions_by_name["log"]
    assert action in window.help_menu.actions()
    action.trigger()
    assert shown == ["Log"]
