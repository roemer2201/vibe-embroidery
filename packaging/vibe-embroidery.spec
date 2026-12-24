# PyInstaller description of the bundle, for Windows and Linux.
#
# One folder with two programs that share all libraries:
#   vibe-embroidery      graphical application
#   vibe-embroidery-cli  command line
#
# Build it with packaging/build-package.sh or packaging/build-windows.ps1.

import re
import sys
from pathlib import Path

from PyInstaller.depend.bindepend import get_imports

HERE = Path(SPECPATH)
ROOT = HERE.parent
SOURCE = ROOT / "src"
NAME = "vibe-embroidery"

# Fonts, translations, icons: everything in the package that is not Python code
datas = [
    (str(path), str(path.parent.relative_to(SOURCE)))
    for path in sorted((SOURCE / "vibe_embroidery").rglob("*"))
    if path.is_file() and path.suffix not in (".py", ".pyc")
]
# License texts of everything in the bundle, written by collect_licenses.py
notices = ROOT / "build" / "licenses"
if not notices.is_dir():
    raise SystemExit(f"{notices} is missing, run packaging/collect_licenses.py first")
datas.append((str(notices), "licenses"))

# Large modules that some library would like to use, but this application does not need.
# Of scipy only ndimage and spatial are used; the test suite passes without the others.
excludes = [
    "IPython", "matplotlib", "pandas", "PyQt5", "PyQt6", "PySide2", "pytest", "setuptools",
    "sympy", "tkinter", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick",
]
excludes += [
    f"scipy.{part}"
    for part in (
        "cluster", "datasets", "differentiate", "fftpack", "integrate", "interpolate", "io",
        "misc", "odr", "optimize", "signal", "stats",
    )
]

# Files to leave out. Qt plugins for devices without a desktop are not needed. The GTK theme would bring all of GTK along;
# native file dialogs come through the desktop portal instead.
UNUSED = re.compile(
    r"plugins[/\\](egldeviceintegrations|generic|networkinformation|tls)[/\\]"
    r"|platforms[/\\]\w*(eglfs|linuxfb|minimal|minimalegl|vkkhrdisplay|vnc|direct2d)\."
    r"|platformthemes[/\\]\w*gtk3\."
    r"|opengl32sw\.dll"
    # Graphics drivers of newer systems need the newer version that comes with them.
    r"|^lib(stdc\+\+|gcc_s)\.so"
)


def needed(binaries):
    """Leave out unused plugins and all libraries that only they need."""
    kept = [entry for entry in binaries if not UNUSED.search(entry[0])]
    if sys.platform == "win32":
        return kept  # Qt for Windows brings no additional libraries for its plugins
    by_source = {str(Path(source).resolve()): (dest, source, kind) for dest, source, kind in kept}

    def is_library(entry):
        """Shared libraries next to the program, in contrast to modules and plugins."""
        folder = Path(entry[0]).parent
        return entry[2] == "BINARY" and str(folder) in (".", "PySide6/Qt/lib")

    waiting = [source for source, entry in by_source.items() if not is_library(entry)]
    # The interpreter itself is loaded by the start program.
    waiting += [s for s in by_source if Path(s).name.startswith("libpython")]
    reached = set()
    while waiting:
        source = waiting.pop()
        if source in reached:
            continue
        reached.add(source)
        for _, resolved in get_imports(source):
            target = str(Path(resolved).resolve()) if resolved else None
            if target in by_source:
                waiting.append(target)
    return [entry for source, entry in by_source.items() if source in reached]


# One analysis for both programs: they use the same modules.
both = Analysis(
    [str(HERE / "launch_gui.py"), str(HERE / "launch_cli.py")],
    pathex=[str(SOURCE)], datas=datas, excludes=excludes,
)
both.binaries = needed(both.binaries)
# PyInstaller adds links to Qt's libraries, which must not outlive their targets.
targets = {dest for dest, _, _ in both.binaries}
both.datas = [e for e in both.datas if e[2] != "SYMLINK" or e[1] in targets]
modules = PYZ(both.pure)


def program(start, name, console):
    """A start program that runs only its own script."""
    scripts = [e for e in both.scripts if not e[0].startswith("launch_") or e[0] == start]
    icon = str(ROOT / "build" / "icon.ico") if sys.platform == "win32" else None
    return EXE(
        modules, scripts, exclude_binaries=True, name=name, console=console, icon=icon, upx=False,
    )


COLLECT(
    program("launch_gui", NAME, False), program("launch_cli", f"{NAME}-cli", True),
    both.binaries, both.datas, name=NAME, upx=False,
)
