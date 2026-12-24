"""The list of supported formats and the file level read and write functions."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vibe_embroidery.core.hoops import HoopCodeChoice
from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.formats import dst, jef
from vibe_embroidery.formats.base import (
    DesignFile,
    FormatError,
    WriteOptions,
    WriteReport,
    verify_written,
)


@dataclass(frozen=True)
class FileFormat:
    """A machine file format."""

    id: str
    extension: str
    description: str
    decode: Callable[[bytes, str], DesignFile]
    encode: Callable[[StitchPlan, WriteOptions], tuple[bytes, HoopCodeChoice | None]]


FORMATS: tuple[FileFormat, ...] = (
    FileFormat("jef", ".jef", "Janome JEF", jef.decode, jef.encode),
    FileFormat("dst", ".dst", "Tajima DST", dst.decode, dst.encode),
)


def format_for_path(path: str | os.PathLike[str]) -> FileFormat:
    """The format that belongs to the extension of ``path``."""
    extension = Path(path).suffix.lower()
    for candidate in FORMATS:
        if candidate.extension == extension:
            return candidate
    raise FormatError("unsupported file type: {extension}", extension=extension or "-")


def read_design(path: str | os.PathLike[str]) -> DesignFile:
    """Read a DST or JEF file."""
    source = Path(path)
    file_format = format_for_path(source)
    design = file_format.decode(source.read_bytes(), source.stem)
    if len(design.plan) == 0:
        raise FormatError("the file contains no stitches")
    return design


def encode_design(
    plan: StitchPlan, file_format: FileFormat, options: WriteOptions
) -> tuple[bytes, WriteReport]:
    """Create the file content and prove that it reads back exactly as planned."""
    if len(plan) == 0:
        raise FormatError("the design contains no stitches")
    data, hoop = file_format.encode(plan, options)
    verify_written(plan, file_format.decode(data, options.name).plan, options)
    return data, WriteReport(file_format.id, len(data), len(plan.flat), hoop)


def write_design(
    plan: StitchPlan, path: str | os.PathLike[str], options: WriteOptions | None = None
) -> WriteReport:
    """Write a DST or JEF file. An existing file is only replaced after success."""
    target = Path(path)
    data, report = encode_design(plan, format_for_path(target), options or WriteOptions())
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".vemb-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # mkstemp creates private files; give the result ordinary permissions.
        if os.name == "posix":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return report
