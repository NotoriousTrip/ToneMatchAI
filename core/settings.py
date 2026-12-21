"""User settings: shipped defaults (``config/settings.json``) + the user's file.

The user's values live in ``<data>\\config\\settings.json``. The data folder
itself can be moved: the choice is kept in a small pointer file at the
default location (``%LOCALAPPDATA%\\ToneMatchAI\\data_location.json``) and
takes effect at the next start.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from core.app_paths import AppPaths, atomic_write_bytes

SHIPPED = Path(__file__).resolve().parents[1] / "config" / "settings.json"
DEFAULTS = {
    "matching_intensity_pct": 75,
    "step_timeout_s": 15,
    "import_timeout_s": 45,
    "launch_openstudio_if_closed": False,
    "first_run_done": False,
    "last_openstudio_version": None,
}
LIMITS = {"matching_intensity_pct": (0, 100), "step_timeout_s": (5, 120), "import_timeout_s": (10, 300)}


class Settings:
    def __init__(self, paths: AppPaths, shipped: Path = SHIPPED) -> None:
        self.file = paths.config / "settings.json"
        values = dict(DEFAULTS)
        for src in (shipped, self.file):
            try:
                values.update({k: v for k, v in json.loads(src.read_text(encoding="utf-8")).items() if k in DEFAULTS})
            except (OSError, ValueError, AttributeError):
                pass
        self.values = values

    def get(self, key: str):
        return self.values[key]

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        if key in LIMITS:
            lo, hi = LIMITS[key]
            value = type(DEFAULTS[key])(value)
            if not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
        self.values[key] = value
        atomic_write_bytes(self.file, json.dumps(self.values, indent=2).encode("utf-8"))


def _pointer_file() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "ToneMatchAI" / "data_location.json" if local else None


def resolve_data_root() -> AppPaths:
    """AppPaths, honouring TONEMATCH_DATA_DIR first, then a moved data folder."""
    if os.environ.get("TONEMATCH_DATA_DIR"):
        return AppPaths.default()
    ptr = _pointer_file()
    if ptr and ptr.is_file():
        try:
            target = Path(json.loads(ptr.read_text(encoding="utf-8"))["path"])
            return AppPaths(target)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return AppPaths.default()


def set_data_root(target: Path | None) -> Path:
    """Remember a new data folder for the next start (None = back to the default)."""
    ptr = _pointer_file()
    if ptr is None:
        raise RuntimeError("LOCALAPPDATA is not set; the data folder cannot be moved.")
    if target is None:
        ptr.unlink(missing_ok=True)
        return AppPaths.default().root
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(ptr, json.dumps({"path": str(target)}, indent=2).encode("utf-8"))
    return target
