"""Project rules for the source code."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CODE = {".py", ".sh", ".ps1", ".bat", ".toml", ".yml", ".yaml", ".spec", ".cfg", ".svg", ".qss",
        ".desktop", ".xml", ".iss", ".service"}  # fmt: skip
SKIP = {".git", ".venv", "venv", "build", "dist", "out", "node_modules"}


def code_files():
    for path in sorted(ROOT.rglob("*")):
        parts = path.relative_to(ROOT).parts
        is_code = path.suffix in CODE or path.name == "rules"
        if path.is_file() and is_code and not SKIP.intersection(parts):
            yield path


@pytest.mark.parametrize("path", list(code_files()), ids=lambda p: str(p.relative_to(ROOT)))
def test_code_is_ascii_only(path):
    text = path.read_bytes()
    bad = [n for n, line in enumerate(text.splitlines(), 1) if any(b > 126 for b in line)]
    assert not bad, f"non-ASCII characters in lines {bad}"
