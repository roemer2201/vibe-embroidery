"""Safe writing: an existing file is only replaced after success."""

from __future__ import annotations

import contextlib
import errno
import os
import re
import secrets
from pathlib import Path


def safe_name(name: str, fallback: str = "design") -> str:
    """A file name without characters that Windows or Linux do not allow."""
    text = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name).strip(" .")
    return text[:100] or fallback


def write_atomically(path: str | os.PathLike[str], data: bytes) -> None:
    """Write a file completely or not at all."""
    target = Path(path)
    try:
        _replace(target, data)
    except OSError as error:
        # Name the file that the user knows instead of the temporary one.
        reason = error.strerror or str(error)
        raise OSError(error.errno or errno.EIO, reason, str(target)) from error


def _replace(target: Path, data: bytes) -> None:
    # Let the OS apply the umask at creation time. Temporarily clearing it would
    # affect all worker threads. Never make a private project readable by others.
    mode = 0o666
    if os.name == "posix":
        with contextlib.suppress(FileNotFoundError):
            mode &= target.stat().st_mode
    temporary = target.parent / f".vemb-{secrets.token_hex(16)}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    handle = os.open(temporary, flags, mode)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            # USB sticks are often pulled out right after saving.
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
