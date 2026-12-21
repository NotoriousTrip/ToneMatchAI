"""Equipment profiles: several rigs, each with its own dry bass sample.

Stored in ``<data>\\config\\equipment_profiles.json``::

    {"version": 1, "active": "Default",
     "profiles": {"Default": {"equipment": {...}, "dry_sample": "C:/.../sample.wav"}}}

The first profile is created from the shipped ``config/default_equipment.json``.
A sample chosen before profiles existed (``user_sample.json``) is moved into
the default profile once.
"""
from __future__ import annotations

import json
from pathlib import Path

from core.app_paths import AppPaths, atomic_write_bytes

SHIPPED_DEFAULT = Path(__file__).resolve().parents[1] / "config" / "default_equipment.json"
DEFAULT_NAME = "Default"


class ProfileError(ValueError):
    pass


class EquipmentProfiles:
    def __init__(self, paths: AppPaths, shipped_default: Path = SHIPPED_DEFAULT) -> None:
        self.paths = paths
        self.file = paths.config / "equipment_profiles.json"
        self.shipped_default = shipped_default
        self._data = self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> dict:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if isinstance(data.get("profiles"), dict) and data["profiles"]:
                if data.get("active") not in data["profiles"]:
                    data["active"] = next(iter(data["profiles"]))
                return data
        except (OSError, ValueError, AttributeError):
            pass
        try:
            equipment = json.loads(self.shipped_default.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            equipment = {}
        data = {"version": 1, "active": DEFAULT_NAME,
                "profiles": {DEFAULT_NAME: {"equipment": equipment, "dry_sample": None}}}
        legacy = self.paths.config / "user_sample.json"
        try:
            old = json.loads(legacy.read_text(encoding="utf-8")).get("path")
            if old:
                data["profiles"][DEFAULT_NAME]["dry_sample"] = old
        except (OSError, ValueError, AttributeError):
            pass
        self._data = data
        self._save()
        return data

    def _save(self) -> None:
        atomic_write_bytes(self.file, json.dumps(self._data, indent=2).encode("utf-8"))

    # ---------------------------------------------------------------- profiles
    def names(self) -> list[str]:
        return list(self._data["profiles"])

    @property
    def active(self) -> str:
        return self._data["active"]

    def set_active(self, name: str) -> None:
        if name not in self._data["profiles"]:
            raise ProfileError(f"No profile named '{name}'")
        self._data["active"] = name
        self._save()

    def equipment(self, name: str | None = None) -> dict:
        return dict(self._data["profiles"][name or self.active].get("equipment") or {})

    def set_equipment(self, equipment: dict, name: str | None = None) -> None:
        self._data["profiles"][name or self.active]["equipment"] = dict(equipment)
        self._save()

    def create(self, name: str, *, copy_from: str | None = None) -> None:
        name = name.strip()
        if not name:
            raise ProfileError("Enter a profile name.")
        if name in self._data["profiles"]:
            raise ProfileError(f"A profile named '{name}' already exists.")
        src = self._data["profiles"].get(copy_from or self.active, {})
        self._data["profiles"][name] = {"equipment": dict(src.get("equipment") or {}), "dry_sample": None}
        self._save()

    def rename(self, old: str, new: str) -> None:
        new = new.strip()
        if old not in self._data["profiles"]:
            raise ProfileError(f"No profile named '{old}'")
        if not new or new in self._data["profiles"]:
            raise ProfileError("Choose a new, unused name.")
        self._data["profiles"] = {(new if k == old else k): v for k, v in self._data["profiles"].items()}
        if self._data["active"] == old:
            self._data["active"] = new
        self._save()

    def delete(self, name: str) -> None:
        """Forget a profile (its sample file is kept on disk)."""
        if name not in self._data["profiles"]:
            raise ProfileError(f"No profile named '{name}'")
        if len(self._data["profiles"]) == 1:
            raise ProfileError("At least one equipment profile is needed.")
        del self._data["profiles"][name]
        if self._data["active"] == name:
            self._data["active"] = next(iter(self._data["profiles"]))
        self._save()

    # ---------------------------------------------------------------- samples
    def sample(self, name: str | None = None) -> Path | None:
        p = self._data["profiles"][name or self.active].get("dry_sample")
        return Path(p) if p and Path(p).is_file() else None

    def set_sample(self, path: Path | None, name: str | None = None) -> None:
        self._data["profiles"][name or self.active]["dry_sample"] = str(path) if path else None
        self._save()
