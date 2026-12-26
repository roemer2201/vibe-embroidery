"""Every text of the user interface has a complete German translation."""

import ast
import builtins
import json
import re
from pathlib import Path

import pytest

import vibe_embroidery
from vibe_embroidery.core.checks import MESSAGES
from vibe_embroidery.core.fabrics import FABRICS
from vibe_embroidery.core.threads import janome_chart

pytest.importorskip("PySide6.QtWidgets")

from vibe_embroidery.ui import names
from vibe_embroidery.ui.simulation import ROLE_TEXTS

SOURCE = Path(vibe_embroidery.__file__).parent
CATALOGUE = SOURCE / "ui" / "translations" / "de.json"
FIELD = re.compile(r"\{(\w+)[^}]*\}")


def constant(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def texts():
    """All texts that can reach the user, with the place where they were found."""
    found = {}
    for path in sorted(SOURCE.rglob("*.py")):
        if path.name == "cli.py":
            continue  # the command line speaks English only
        for node in ast.walk(ast.parse(path.read_text(encoding="ascii"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = getattr(node.func, "id", "")
            is_error = name.endswith("Error") and not hasattr(builtins, name)
            if (name == "tr" and "ui" in path.parts) or is_error:
                text = constant(node.args[0])
                if text is not None:
                    found.setdefault(text, f"{path.name}:{node.lineno}")
    tables = [v for k, v in vars(names).items() if k.isupper() and isinstance(v, dict)]
    for table in [*tables, MESSAGES, ROLE_TEXTS]:
        for text in table.values():
            found.setdefault(text, "table")
    for item in (*FABRICS, *janome_chart()):
        found.setdefault(item.name, "name")
    for text in ("Frame", "Light theme", "Dark theme"):
        found.setdefault(text, "listed by hand")
    return found


def catalogue():
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))


def test_nothing_is_missing():
    missing = {t: place for t, place in texts().items() if t not in catalogue()}
    assert missing == {}


def test_nothing_is_superfluous():
    assert set(catalogue()) - set(texts()) == set()


def test_values_and_shortcuts_are_kept():
    for source, translation in catalogue().items():
        assert set(FIELD.findall(source)) == set(FIELD.findall(translation)), source
        assert source.count("&") == translation.count("&"), source
        assert source.endswith("...") == translation.endswith("..."), source
        assert source[:1].isspace() == translation[:1].isspace(), source


def test_texts_are_german():
    """Umlauts are written properly instead of being replaced."""
    joined = " ".join(catalogue().values())
    assert "\u00fc" in joined
    assert not re.search(r"\b(fuer|ueber|Groesse|Laenge|zurueck)\b", joined)
