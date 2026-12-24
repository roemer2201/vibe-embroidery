"""Safe writing: an existing file is only replaced after success."""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from pathlib import Path


def safe_name(name: str, fallback: str = "design") -> str:
    """A file name without characters that Windows or Linux do not allow."""
    text = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name).strip(" .")
    return text[:100] or fallback


def write_atomically(path: str | os.PathLike[str], data: bytes) -> None:
    """Write a file completely or not at all."""
    target = Path(path)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".vemb-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            # USB sticks are often pulled out right after saving.
            os.fsync(stream.fileno())
        if os.name == "posix":
            # Temporary files are private; give the result ordinary permissions. FAT, the
            # file system of USB sticks, knows no permissions and may refuse this.
            umask = os.umask(0)
            os.umask(umask)
            with contextlib.suppress(OSError):
                os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
