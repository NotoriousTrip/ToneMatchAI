"""Restore history: one backup per Apply, stepped back one at a time.

Every Apply first exports the rack's current tone to ``<data>\\backups``
(see :mod:`integrations.openstudio_bridge`) and pushes an entry here. Restore
re-imports the newest entry that still has a valid backup file and, once
OpenStudio confirms it, pops it - so pressing Restore again goes one Apply
further back. A Restore never makes a new backup (no backup of a backup).

The stack is kept in ``<data>\\config\\restore_history.json`` so it survives a
restart. Each entry records which tone it returns to (the rack's preset name
before that Apply, when it could be read) and which preset the Apply loaded.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from core.app_paths import atomic_write_bytes

SESSION_ID = uuid.uuid4().hex[:8]   # one ToneMatch AI run = one apply session
MAX_ENTRIES = 50


@dataclass
class RestoreEntry:
    backup_file: str
    applied_preset: str                 # what the Apply loaded
    previous_preset: str | None         # rack's preset name before the Apply (None = unreadable)
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    session: str = SESSION_ID

    @property
    def path(self) -> Path:
        return Path(self.backup_file)

    def describe(self) -> str:
        before = f"'{self.previous_preset}'" if self.previous_preset else "the tone that was loaded"
        return f"{before} (as it was before '{self.applied_preset}' was applied at {self.created.replace('T', ' ')})"


class RestoreHistory:
    def __init__(self, file: Path, validator=None) -> None:
        """``validator(path) -> None`` raises if a backup file is unusable."""
        self.file = Path(file)
        self._validate = validator or (lambda p: None)

    # ---------------------------------------------------------------- storage
    def entries(self) -> list[RestoreEntry]:
        """Oldest first."""
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
            return [RestoreEntry(**e) for e in raw.get("entries", [])]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self, entries: list[RestoreEntry]) -> None:
        data = {"version": 1, "entries": [asdict(e) for e in entries[-MAX_ENTRIES:]]}
        atomic_write_bytes(self.file, json.dumps(data, indent=2).encode("utf-8"))

    # ---------------------------------------------------------------- stack
    def push(self, backup_file: Path, applied_preset: str, previous_preset: str | None) -> RestoreEntry:
        entry = RestoreEntry(str(backup_file), applied_preset, previous_preset)
        entries = self.entries()
        entries.append(entry)
        self._save(entries)
        return entry

    def _usable(self, entry: RestoreEntry) -> str | None:
        """None if usable, else why not."""
        if not entry.path.is_file():
            return "the backup file is missing"
        try:
            self._validate(entry.path)
        except Exception as exc:  # noqa: BLE001 - any validation failure makes it unusable
            return f"the backup file is not valid ({exc})"
        return None

    def peek(self) -> tuple[RestoreEntry | None, list[str]]:
        """Newest usable entry, plus notes about newer entries that had to be skipped."""
        skipped = []
        for entry in reversed(self.entries()):
            why = self._usable(entry)
            if why is None:
                return entry, skipped
            skipped.append(f"Skipped backup {entry.path.name}: {why}.")
        return None, skipped

    def pop(self, entry: RestoreEntry) -> None:
        """Remove ``entry`` and every newer entry (those were skipped as unusable)."""
        entries = self.entries()
        for i in range(len(entries) - 1, -1, -1):
            if entries[i].backup_file == entry.backup_file and entries[i].created == entry.created:
                self._save(entries[:i])
                return

    def depth(self) -> int:
        return sum(1 for e in self.entries() if self._usable(e) is None)

    def clear(self) -> None:
        self._save([])
