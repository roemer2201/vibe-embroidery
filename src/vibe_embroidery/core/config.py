"""User settings, shared by the graphical application and the command line."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from vibe_embroidery import APP_ID
from vibe_embroidery.core.fabrics import DEFAULT_FABRIC_ID
from vibe_embroidery.core.files import write_atomically
from vibe_embroidery.core.hoops import DEFAULT_HOOP_ID, JEF_PLACEHOLDER

log = logging.getLogger(__name__)

_ENVIRONMENT_VARIABLE = "VIBE_EMBROIDERY_CONFIG_DIR"
_MAX_RECENT = 10


def config_dir() -> Path:
    """The directory for user settings, following the conventions of the platform."""
    override = os.environ.get(_ENVIRONMENT_VARIABLE)
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / APP_ID
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / APP_ID


@dataclass
class Config:
    """Persistent user settings."""

    language: str = ""  # empty = follow the system
    theme: str = "auto"  # auto, light, dark
    hoop_id: str = DEFAULT_HOOP_ID
    fabric_id: str = DEFAULT_FABRIC_ID
    # Hoop id -> JEF hoop code read from an existing file for that hoop
    hoop_codes: dict[str, int] = field(default_factory=dict)
    recent_files: list[str] = field(default_factory=list)
    last_directory: str = ""
    last_export_format: str = "jef"
    export_trims: bool = True
    window: dict[str, str] = field(default_factory=dict)

    @staticmethod
    def path() -> Path:
        return config_dir() / "settings.json"

    @staticmethod
    def load() -> Config:
        """Read the settings. A missing or damaged file yields the defaults."""
        config = Config()
        try:
            data = json.loads(Config.path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return config  # first start
        except (OSError, ValueError) as error:
            log.warning("cannot read the settings: %s", error)
            return config
        if not isinstance(data, dict):
            return config
        for name, default in asdict(config).items():
            value = data.get(name, default)
            if isinstance(value, type(default)):
                setattr(config, name, value)
        config.hoop_codes = {
            k: v
            for k, v in config.hoop_codes.items()
            if type(v) is int and 0 <= v <= 0xFFFFFFFF and v != JEF_PLACEHOLDER
        }
        config.window = {
            k: v for k, v in config.window.items() if isinstance(v, str) and v.isascii()
        }
        config.recent_files = [str(p) for p in config.recent_files][:_MAX_RECENT]
        return config

    def save(self) -> None:
        target = Config.path()
        target.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(asdict(self), indent=2, sort_keys=True)
        write_atomically(target, text.encode("ascii"))

    def add_recent(self, path: str | os.PathLike[str]) -> None:
        entry = str(Path(path).resolve())
        others = [p for p in self.recent_files if p != entry]
        self.recent_files = [entry, *others][:_MAX_RECENT]
