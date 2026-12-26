"""Janome JEF.

Header layout (little endian, 32 bit), as far as it is publicly known:

====== =====================================================================
offset content
====== =====================================================================
0      offset of the first stitch: 0x74 + 8 * number of colours in ordinary JEF
4      flags: 0x14, 0x0A in files without a date, 0x01 in older files of Janome
8      date as text, 14 characters, followed by two zero bytes
24     number of colours
28     number of stitch records
32     hoop code
36     extents of the design from the hoop centre: left, top, right, bottom
52     distance to the edges of the 110 x 110 hoop, -1 where it does not fit
68     the same for the 50 x 50 hoop
84     the same for the 140 x 200 hoop
100    a copy of the previous field, also in files for larger hoops
116    colour index per colour, then the thread type (13) per colour
====== =====================================================================

JEF+, the editable format of Janome, has the same header with the flags 0x01 and the
same stitch records. Extra data can appear before and after the stitch list.
"""

from __future__ import annotations

import io
import struct
from datetime import datetime

import numpy as np
import pystitch
from pystitch import EmbPattern
from pystitch.JefReader import read_jef_stitches

from vibe_embroidery.core.hoops import JEF_PLACEHOLDER, HoopCodeChoice, choose_jef_code
from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.core.threads import Thread, default_threads, janome_chart
from vibe_embroidery.formats.base import (
    UNITS_PER_MM,
    DesignFile,
    FileInfo,
    FormatError,
    WriteOptions,
    pattern_to_plan,
    plan_to_pattern,
    to_units,
)

_HEADER_SIZE = 0x74
_HOOP_CODE_OFFSET = 32
_EXTENTS_OFFSET = 36


def _count_changes(data: bytes, offset: int) -> int:
    """Check record boundaries and count thread changes up to the end of the design."""
    # pystitch silently returns a partial pattern on EOF or an unknown command.
    # Searching for the end bytes is ambiguous inside a jump or the JEF+ details.
    changes = 0
    while offset + 1 < len(data):
        if data[offset] != 0x80:
            offset += 2
            continue
        command = data[offset + 1]
        if command == 0x10:
            return changes
        if command == 0x01:
            changes += 1
        elif command != 0x02:
            raise FormatError("damaged JEF file: unknown stitch command {code}", code=command)
        offset += 4
    raise FormatError("damaged JEF file: incomplete stitch list")


def decode(data: bytes, name: str = "") -> DesignFile:
    """Parse the content of a JEF or JEF+ file."""
    if len(data) < _HEADER_SIZE + 2:
        raise FormatError("not a JEF file: too short")
    offset, flags = struct.unpack_from("<II", data, 0)
    colours, records, hoop_code = struct.unpack_from("<III", data, 24)
    if not _HEADER_SIZE <= offset < len(data) or offset < _HEADER_SIZE + 4 * colours:
        raise FormatError("not a JEF file: the header is inconsistent")

    changes = _count_changes(data, offset)
    chart = janome_chart()
    indexes = struct.unpack_from(f"<{colours}i", data, _HEADER_SIZE)
    pattern = EmbPattern()
    threads: list[Thread] = []
    for index in indexes:
        if index == 0:  # colour 0 stands for a machine stop, not for a thread
            pattern.threadlist.append(None)
        else:
            thread = chart[(abs(index) - 1) % len(chart)]
            threads.append(thread)
            pattern.threadlist.append(thread)
    # Files in the wild sometimes contain more colour changes than colours.
    padding = default_threads(max(1, changes + 1 - colours))
    pattern.threadlist.extend(padding)
    threads.extend(padding)

    stream = io.BytesIO(data)
    stream.seek(offset)
    try:
        read_jef_stitches(stream, pattern, {})
    except Exception as error:  # the library raises whatever the damaged data triggers
        raise FormatError("damaged JEF file: {error}", error=error) from error

    extents = struct.unpack_from("<4i", data, _EXTENTS_OFFSET)
    fields = {
        "flags": f"0x{flags:02x}",
        "date": _date_text(data[8:22]),
        "colours": str(colours),
        "records": str(records),
        "extents": " / ".join(f"{v / UNITS_PER_MM:g}" for v in extents),
    }
    info = FileInfo("JEF", name, hoop_code=hoop_code, fields=fields)
    return DesignFile(pattern_to_plan(pattern, threads), info)


def encode(plan: StitchPlan, options: WriteOptions) -> tuple[bytes, HoopCodeChoice]:
    """Create the content of a JEF file."""
    pattern = plan_to_pattern(plan, options)
    stream = io.BytesIO()
    # For stops without a new thread, the library writes the colour 0 and the present
    # colour by turns. Two equal entries in a row do not occur in files of Janome.
    # Machines cut the thread only after three empty jumps in a row.
    pystitch.write_jef(pattern, stream, {"trims": options.trims, "trim_at": 3})
    data = bytearray(stream.getvalue())

    width, height = plan.bounds.required_field(options.centre)
    if options.hoop_code is not None:
        choice = HoopCodeChoice(options.hoop_code, options.hoop_code != JEF_PLACEHOLDER)
    else:
        choice = choose_jef_code(width, height, options.hoop, options.learned_hoop_codes)
    if not 0 <= choice.code <= 0xFFFFFFFF:
        raise FormatError("invalid JEF hoop code: {code}", code=choice.code)
    struct.pack_into("<I", data, _HOOP_CODE_OFFSET, choice.code)
    _write_extents(data, plan, options)
    return bytes(data), choice


def _write_extents(data: bytearray, plan: StitchPlan, options: WriteOptions) -> None:
    """Correct the extents the library writes.

    The library assumes a centred design, for which the values below equal its own.
    """
    if options.centre:
        half_width = round(round(plan.bounds.width * UNITS_PER_MM) / 2)
        half_height = round(round(plan.bounds.height * UNITS_PER_MM) / 2)
        sides = (half_width, half_height, half_width, half_height)
    else:
        b = plan.bounds
        low, high = to_units(np.array([[b.min_x, b.min_y], [b.max_x, b.max_y]])).tolist()
        sides = (-low[0], -low[1], high[0], high[1])
    values: list[int] = list(sides)
    for width, height in ((110, 110), (50, 50), (140, 200), (140, 200)):
        half = (round(width * 5), round(height * 5))
        edges = [half[i % 2] - side for i, side in enumerate(sides)]
        values.extend(edges if min(edges) >= 0 else [-1] * 4)
    struct.pack_into("<20i", data, _EXTENTS_OFFSET, *values)


def _date_text(raw: bytes) -> str:
    text = raw.decode("ascii", "replace").strip("\x00 ")
    try:
        return datetime.strptime(text, "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""
