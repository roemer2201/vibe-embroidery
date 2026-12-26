"""Shared test configuration."""

import os
import struct

# Qt must not need a display while testing.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from vibe_embroidery.core.config import Config
from vibe_embroidery.core.stitchplan import Lead, PlanStep, StitchPlan, StitchRun
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.formats import WriteOptions, write_design
from vibe_embroidery.ui import i18n, theme
from vibe_embroidery.ui.main_window import MainWindow


@pytest.fixture(autouse=True, scope="session")
def _application(qapp):
    """Reading SVG files creates a smaller application object if there is none yet."""


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """Never touch the real user settings."""
    monkeypatch.setenv("VIBE_EMBROIDERY_CONFIG_DIR", str(tmp_path / "config"))


@pytest.fixture
def rng():
    return np.random.default_rng(20261224)


@pytest.fixture
def sample_plan(rng):
    """Three colours, with a jump, a trim and a sewn connection."""
    chart = janome_chart()

    def walk(count, x, y):
        return np.array([x, y]) + np.cumsum(rng.uniform(-1.2, 1.2, (count, 2)), axis=0)

    return StitchPlan.from_steps(
        [
            PlanStep(chart[9], StitchRun(walk(200, 10, 10))),
            PlanStep(chart[9], StitchRun(walk(50, -20, 5), Lead.JUMP)),
            PlanStep(chart[9], StitchRun(walk(50, -20, 5), Lead.SEW)),
            PlanStep(chart[9], StitchRun(walk(50, 30, -30), Lead.TRIM)),
            PlanStep(chart[11], StitchRun(walk(80, 0, 0), Lead.TRIM)),
            PlanStep(chart[3], StitchRun(walk(80, 5, -5), Lead.TRIM)),
        ]
    )


@pytest.fixture
def editable_jef(sample_plan, tmp_path):
    """The sample as JEF+: the names of the threads stand between header and stitches."""
    path = tmp_path / "editable.jef"
    write_design(sample_plan, path, WriteOptions(hoop_code=42))
    data = path.read_bytes()
    path.unlink()
    start, colours = (struct.unpack_from("<I", data, at)[0] for at in (0, 24))
    head = bytearray(data[:start] + b"225 Red, JANOME\0" * colours + bytes(6))
    struct.pack_into("<II", head, 0, len(head), 1)
    path = tmp_path / "editable.JEF+"
    path.write_bytes(bytes(head) + data[start:])
    return path


# User interface --------------------------------------------------------------


@pytest.fixture
def dialogs(monkeypatch, qapp):
    """Answers for standard dialogs. An unexpected question fails instead of waiting."""
    i18n.install(qapp, "en")
    theme.apply_theme(qapp, "light")

    class Answers:
        def __init__(self):
            self.question = None
            self.open = self.save = self.folder = ""
            self.messages = []

    answers = Answers()

    def ask(parent, title, text, *args, **kwargs):
        answers.messages.append(text)
        assert answers.question is not None, f"unexpected question: {text}"
        return answers.question

    def tell(parent, title, text, *args, **kwargs):
        answers.messages.append(text)

    monkeypatch.setattr(QMessageBox, "question", ask)
    for name in ("warning", "information", "about", "critical"):
        monkeypatch.setattr(QMessageBox, name, tell)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(answers.open), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(answers.save), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(answers.folder))
    return answers


@pytest.fixture
def window(qtbot, dialogs, tmp_path):
    """The main window with an empty design."""
    result = MainWindow(Config(last_directory=str(tmp_path)))
    result.resize(1200, 800)
    qtbot.addWidget(result, before_close_func=lambda w: w.session.mark_saved(tmp_path / "x.vemb"))
    result.show()
    return result
