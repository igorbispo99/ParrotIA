"""The few choices ParrotIA remembers between launches, in one JSON file.

A missing, unreadable or damaged file means defaults: preferences must never
stop the app from opening.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

DEFAULTS = {"open_folder": True}


def settings_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
        return Path(base) / "ParrotIA" / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/parrotia/settings.json"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "parrotia" / "settings.json"


def _read() -> dict:
    try:
        stored = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return stored if isinstance(stored, dict) else {}


def get(name: str) -> bool:
    value = _read().get(name)
    return value if isinstance(value, bool) else DEFAULTS[name]


def save(name: str, value: bool) -> None:
    path = settings_path()
    temporary = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({**_read(), name: value}, indent=2) + "\n"
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass  # keeps working for this session; it just isn't remembered
