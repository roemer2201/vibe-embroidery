"""USB sticks and the folder in which the machine looks for designs.

The Memory Craft 550E reads designs from the folder EMB/Embf (see docs/PLANUNG.md).
"""

from __future__ import annotations

import os
import re
import string
import sys
from dataclasses import dataclass
from pathlib import Path

MACHINE_FOLDER = ("EMB", "Embf")
_DRIVE_REMOVABLE = 2


@dataclass(frozen=True)
class Drive:
    """A removable drive that is ready for use."""

    root: Path
    label: str


def removable_drives() -> list[Drive]:
    """All USB sticks and similar drives."""
    return _windows_drives() if sys.platform == "win32" else _linux_drives()


def _linux_drives(mounts: Path = Path("/proc/self/mounts")) -> list[Drive]:
    """Drives that the desktop has mounted for a user."""
    try:
        lines = mounts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    drives = []
    for line in lines:
        fields = line.split(" ")
        if len(fields) < 3:
            continue
        # Blanks and similar characters are written as octal numbers.
        place = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[1])
        root = Path(place)
        parts = root.parts
        if parts[1:2] == ("media",) or parts[1:3] == ("run", "media"):
            drives.append(Drive(root, root.name))
    return sorted(drives, key=lambda d: d.label.lower())


def _windows_drives() -> list[Drive]:
    if sys.platform != "win32":
        return []
    import ctypes  # noqa: PLC0415

    kernel = ctypes.windll.kernel32
    drives = []
    for letter in string.ascii_uppercase[2:]:
        root = f"{letter}:\\"
        if kernel.GetDriveTypeW(root) != _DRIVE_REMOVABLE:
            continue
        name = ctypes.create_unicode_buffer(261)
        # Fails for card readers without a card.
        if kernel.GetVolumeInformationW(root, name, 261, None, None, None, None, 0):
            drives.append(Drive(Path(root), f"{name.value} ({letter}:)".strip()))
    return drives


def machine_folder(root: Path, create: bool = False) -> Path:
    """The design folder on a drive, no matter how its name is spelled there."""
    folder = root
    for name in MACHINE_FOLDER:
        existing = None
        if folder.is_dir():
            with os.scandir(folder) as entries:
                existing = next(
                    (e.name for e in entries if e.name.lower() == name.lower() and e.is_dir()),
                    None,
                )
        folder = folder / (existing or name)
        if create:
            # Never recreate a missing mount point on the local disk.
            folder.mkdir(exist_ok=True)
    return folder
