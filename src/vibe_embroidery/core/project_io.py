"""Project files (.vemb): JSON with all shapes, settings and groups.

Machine files only contain stitches. The project file keeps the shapes, so a design
can still be resized or changed later without losing quality.
"""

from __future__ import annotations

import gzip
import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry

from vibe_embroidery.core.document import DEFAULT_BACKGROUND, Document, Group
from vibe_embroidery.core.elements import (
    CoverStitch,
    Element,
    ShapeElement,
    StitchElement,
    StitchSettings,
    StitchType,
    new_id,
)
from vibe_embroidery.core.errors import AppError
from vibe_embroidery.core.fabrics import DEFAULT_FABRIC_ID
from vibe_embroidery.core.hoops import DEFAULT_HOOP_ID
from vibe_embroidery.core.stitchplan import Lead, StitchRun
from vibe_embroidery.core.threads import Thread

EXTENSION = ".vemb"
_FORMAT = "vibe-embroidery"
_VERSION = 1


class ProjectError(AppError):
    """The project file cannot be read."""


def document_to_dict(document: Document) -> dict[str, Any]:
    return {
        "format": _FORMAT,
        "version": _VERSION,
        "name": document.name,
        "hoop": document.hoop_id,
        "fabric": document.fabric_id,
        "background": document.background,
        "groups": [
            {
                "id": g.id,
                "name": g.name,
                "recipe": dict(g.recipe) if g.recipe is not None else None,
                "matrix": np.round(g.matrix, 9).tolist(),
            }
            for g in document.groups.values()
        ],
        "elements": [_element_to_dict(e) for e in document.elements],
    }


def document_from_dict(data: Mapping[str, Any]) -> Document:
    if data.get("format") != _FORMAT:
        raise ProjectError("not a Vibe Embroidery project")
    if int(data.get("version", 0)) > _VERSION:
        raise ProjectError("the project was saved by a newer version of the application")
    try:
        groups = {
            g["id"]: Group(g["id"], g["name"], g.get("recipe"), np.array(g["matrix"], dtype=float))
            for g in data.get("groups", [])
        }
        return Document(
            name=str(data.get("name", "")),
            elements=tuple(_element_from_dict(e) for e in data.get("elements", [])),
            groups=groups,
            hoop_id=str(data.get("hoop", DEFAULT_HOOP_ID)),
            fabric_id=str(data.get("fabric", DEFAULT_FABRIC_ID)),
            background=str(data.get("background", DEFAULT_BACKGROUND)),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ProjectError("damaged project file: {error}", error=error) from error


def save_project(document: Document, path: str | os.PathLike[str]) -> None:
    """Write a project file; an existing file is only replaced after success."""
    target = Path(path)
    text = json.dumps(document_to_dict(document), separators=(",", ":"), ensure_ascii=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".vemb-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(gzip.compress(text.encode("ascii"), mtime=0))
        if os.name == "posix":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load_project(path: str | os.PathLike[str]) -> Document:
    raw = Path(path).read_bytes()
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProjectError("damaged project file: {error}", error=error) from error
    if not isinstance(data, dict):
        raise ProjectError("not a Vibe Embroidery project")
    return document_from_dict(data)


# Elements ------------------------------------------------------------------


def _element_to_dict(element: Element) -> dict[str, Any]:
    common = {
        "id": element.id,
        "name": element.name,
        "group": element.group,
        "visible": element.visible,
        "thread": thread_to_dict(element.thread),
    }
    if isinstance(element, ShapeElement):
        return {
            "kind": "shape",
            **common,
            "settings": settings_to_dict(element.settings),
            "patch": element.patch,
            "geometry": _geometry_to_dict(element.geometry),
        }
    return {
        "kind": "stitches",
        **common,
        "runs": [
            {
                "lead": r.lead.value,
                "stop": r.stop,
                "points": np.round(r.points, 4).ravel().tolist(),
            }
            for r in element.runs
        ],
    }


def _element_from_dict(data: Mapping[str, Any]) -> Element:
    common: dict[str, Any] = {
        "id": str(data.get("id") or new_id()),
        "name": str(data.get("name", "")),
        "group": str(data.get("group", "")),
        "visible": bool(data.get("visible", True)),
        "thread": thread_from_dict(data["thread"]),
    }
    if data["kind"] == "shape":
        return ShapeElement(
            geometry=shape(data["geometry"]),
            settings=settings_from_dict(data["settings"]),
            patch=str(data.get("patch", "#d9c7a8")),
            **common,
        )
    if data["kind"] == "stitches":
        runs = tuple(
            StitchRun(np.array(r["points"], dtype=float), Lead(r["lead"]), bool(r["stop"]))
            for r in data["runs"]
        )
        return StitchElement(runs=runs, **common)
    raise ProjectError("unknown kind of element: {kind}", kind=data["kind"])


def _geometry_to_dict(geometry: BaseGeometry) -> dict[str, Any]:
    def rounded(value: Any) -> Any:
        if isinstance(value, (tuple, list)):
            return [rounded(v) for v in value]
        return round(float(value), 5)

    data = mapping(geometry)
    return {"type": data["type"], "coordinates": rounded(data["coordinates"])}


def thread_to_dict(thread: Thread) -> dict[str, str]:
    return {"rgb": thread.hex, "name": thread.name, "code": thread.code, "brand": thread.brand}


def thread_from_dict(data: Mapping[str, Any]) -> Thread:
    return Thread.from_hex(
        data["rgb"], data.get("name", ""), data.get("code", ""), data.get("brand", "")
    )


def settings_to_dict(settings: StitchSettings) -> dict[str, Any]:
    return {
        **asdict(settings),
        "stitch_type": settings.stitch_type.value,
        "cover": settings.cover.value,
    }


def settings_from_dict(data: Mapping[str, Any]) -> StitchSettings:
    known = set(StitchSettings.__dataclass_fields__)
    values = {k: v for k, v in data.items() if k in known}
    values["stitch_type"] = StitchType(values.get("stitch_type", StitchType.FILL.value))
    values["cover"] = CoverStitch(values.get("cover", CoverStitch.SATIN.value))
    return StitchSettings(**values)
