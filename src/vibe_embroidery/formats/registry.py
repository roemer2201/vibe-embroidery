"""The list of supported formats and the file level read and write functions."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from vibe_embroidery.core.files import write_atomically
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
    also_reads: tuple[str, ...] = ()  # further extensions that can only be opened


FORMATS: tuple[FileFormat, ...] = (
    FileFormat("jef", ".jef", "Janome JEF", jef.decode, jef.encode, also_reads=(".jef+",)),
    FileFormat("dst", ".dst", "Tajima DST", dst.decode, dst.encode),
)


# The extensions of all files that can be opened
READABLE: tuple[str, ...] = tuple(e for f in FORMATS for e in (f.extension, *f.also_reads))


def format_for_path(path: str | os.PathLike[str], reading: bool = False) -> FileFormat:
    """The format that belongs to the extension of ``path``."""
    extension = Path(path).suffix.lower()
    for candidate in FORMATS:
        if extension == candidate.extension or (reading and extension in candidate.also_reads):
            return candidate
    raise FormatError("unsupported file type: {extension}", extension=extension or "-")


def read_design(path: str | os.PathLike[str]) -> DesignFile:
    """Read a DST, JEF or JEF+ file."""
    source = Path(path)
    file_format = format_for_path(source, reading=True)
    design = file_format.decode(source.read_bytes(), source.stem)
    if len(design.plan) == 0:
        raise FormatError("the file contains no stitches")
    # The header flags of JEF+ are also used by older JEF files.
    if source.suffix.lower() in file_format.also_reads:
        info = replace(design.info, format=source.suffix[1:].upper())
        return replace(design, info=info)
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
    write_atomically(target, data)
    return report
