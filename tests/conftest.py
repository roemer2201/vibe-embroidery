"""Shared test configuration."""

import os

# Qt must not need a display while testing.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest

from vibe_embroidery.core.stitchplan import Lead, PlanStep, StitchPlan, StitchRun
from vibe_embroidery.core.threads import janome_chart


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
