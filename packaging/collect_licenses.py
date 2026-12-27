"""Collect the license texts of all bundled components for redistribution.

The texts come from the metadata of the installed packages. Run it with the same Python
environment that PyInstaller uses. It fails if a package comes without a license text,
so that nothing is forgotten silently.
"""

from __future__ import annotations

import shutil
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "build" / "licenses"

# Distributions that end up in the bundle. PyInstaller itself contributes its bootloader.
PACKAGES = (
    "numpy",
    "pillow",
    "pyinstaller",
    "pystitch",
    "PySide6_Essentials",
    "scipy",
    "shapely",
    "shiboken6",
    "uharfbuzz",
)
# The packages of Qt contain no license texts.
_LGPL = [ROOT / "packaging" / "licenses" / name for name in ("LGPL-3.0.txt", "GPL-3.0.txt")]
_WORDS = ("license", "licence", "copying", "notice", "authors")


def license_files(distribution: metadata.Distribution) -> list[Path]:
    """All files of a distribution that look like license texts."""
    found = []
    for entry in distribution.files or []:
        inside = ".dist-info" in str(entry) or "license" in str(entry.parent).lower()
        if inside and any(word in entry.name.lower() for word in _WORDS):
            path = Path(str(entry.locate()))
            if path.is_file():
                found.append(path)
    return found


def main() -> int:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    overview = [
        "This program contains the following components. Their license texts are in the",
        "folders next to this file. The licenses of the fonts (SIL Open Font License 1.1)",
        "are stored together with the fonts.",
        "",
    ]
    problems = []
    for name in PACKAGES:
        distribution = metadata.distribution(name)
        info = distribution.metadata
        license_name = info.get("License-Expression") or info.get("License") or ""
        if not license_name or "\n" in license_name:
            classifiers = info.get_all("Classifier") or []
            names = [c.split(" :: ")[-1] for c in classifiers if c.startswith("License ::")]
            license_name = ", ".join(names) or "see the license text"
        files = license_files(distribution)
        if not files and "LGPL-3.0" in license_name:
            files = _LGPL
        if not files:
            problems.append(name)
        folder = TARGET / name
        folder.mkdir()
        for number, path in enumerate(files):
            target = folder / path.name
            if target.exists():
                target = folder / f"{number}-{path.name}"
            shutil.copyfile(path, target)
        overview.append(f"{info['Name']} {distribution.version}: {license_name}")
    python = Path(sys.base_prefix)
    candidates = [*python.glob("LICENSE*"), *python.glob("lib/python3*/LICENSE.txt")]
    if candidates:
        (TARGET / "python").mkdir()
        shutil.copyfile(candidates[0], TARGET / "python" / "LICENSE.txt")
    overview.append(f"Python {sys.version.split()[0]}: PSF License Agreement")
    overview += [
        "",
        "Qt is used under the terms of the GNU LGPL version 3. Its libraries are separate",
        "files in this program and can be replaced by other builds of the same version.",
        "The source code is available from https://download.qt.io/official_releases/qt/",
    ]
    (TARGET / "README.txt").write_text("\n".join(overview) + "\n", encoding="ascii")
    print("\n".join(overview))
    if problems:
        print(f"no license text for: {', '.join(problems)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
