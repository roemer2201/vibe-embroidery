"""Tajima DST: stitches only, no colour information."""

from __future__ import annotations

import io

import numpy as np
import pystitch
from pystitch import EmbPattern
from pystitch.EmbConstant import COLOR_CHANGE

from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.core.threads import Thread, default_threads
from vibe_embroidery.formats.base import (
    DesignFile,
    FileInfo,
    FormatError,
    WriteOptions,
    ascii_name,
    pattern_to_plan,
    plan_to_pattern,
)

_HEADER_SIZE = 512
_LABEL_LENGTH = 16


def _has_end_mark(data: bytes) -> bool:
    """Whether the design is complete. The number of stitches in the header is often wrong."""
    body = np.frombuffer(data, np.uint8, offset=_HEADER_SIZE)
    records = body[: len(body) // 3 * 3].reshape(-1, 3)
    return bool(((records[:, 2] & 0xF3) == 0xF3).any())


def decode(data: bytes, name: str = "") -> DesignFile:
    """Parse the content of a DST file."""
    if len(data) < _HEADER_SIZE + 3 or not data.lstrip()[:3] == b"LA:":
        raise FormatError("not a DST file")
    if not _has_end_mark(data):  # pystitch would return the first part without a word
        raise FormatError("damaged DST file: incomplete stitch list")
    pattern = EmbPattern()
    try:
        pystitch.read_dst(io.BytesIO(data), {}, pattern)
    except Exception as error:  # the library raises whatever the damaged data triggers
        raise FormatError("damaged DST file: {error}", error=error) from error
    label = str(pattern.get_metadata("name", "") or "").strip()
    blocks = 1 + pattern.count_stitch_commands(COLOR_CHANGE)
    own = [Thread(rgb=(t.get_red(), t.get_green(), t.get_blue()), name=t.description or "",
                  code=t.catalog_number or "") for t in pattern.threadlist]  # fmt: skip
    has_colours = len(own) >= blocks
    threads = own if has_colours else default_threads(blocks)
    fields = {
        key: str(pattern.get_metadata(key)).strip()
        for key in ("ST", "CO", "+X", "-X", "+Y", "-Y")
        if pattern.get_metadata(key) is not None
    }
    info = FileInfo("DST", label or name, has_colours=has_colours, fields=fields)
    return DesignFile(pattern_to_plan(pattern, threads), info)


def encode(plan: StitchPlan, options: WriteOptions) -> tuple[bytes, None]:
    """Create the content of a DST file."""
    pattern = plan_to_pattern(plan, options)
    # The label has a fixed width; anything longer would shift the whole header.
    pattern.metadata("name", ascii_name(options.name, _LABEL_LENGTH) or "Untitled")
    stream = io.BytesIO()
    pystitch.write_dst(pattern, stream, {"trim_at": 3})
    return stream.getvalue(), None
