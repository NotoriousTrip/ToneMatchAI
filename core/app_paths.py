"""ToneMatch AI data directories and safe file helpers.

All application data lives under ``%LOCALAPPDATA%\\ToneMatchAI\\``. On
non-Windows machines (used only for development and tests) the folder falls
back to ``~/.local/share/ToneMatchAI`` or the ``TONEMATCH_DATA_DIR`` override.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

SUBDIRS = (
    "presets",
    "captures",
    "impulse_responses",
    "analysis",
    "backups",
    "logs",
    "config",
    "staging",
)


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @classmethod
    def default(cls) -> "AppPaths":
        override = os.environ.get("TONEMATCH_DATA_DIR")
        if override:
            return cls(Path(override))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return cls(Path(local) / "ToneMatchAI")
        return cls(Path.home() / ".local" / "share" / "ToneMatchAI")

    def ensure(self) -> "AppPaths":
        for name in SUBDIRS:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        return self

    def __getattr__(self, name: str) -> Path:  # presets, backups, logs, ...
        if name in SUBDIRS:
            return self.root / name
        raise AttributeError(name)


_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def sanitize_preset_name(name: str, max_len: int = 80) -> str:
    """Apply the same rules as OpenStudio's ``sanitizePresetName``.

    Source: ``frontend/src/components/NAMRackPanel.tsx``: replace
    ``<>:"/\\|?*`` and control characters with a space, collapse whitespace,
    trim, cut to 80 characters.
    """
    cleaned = _INVALID.sub(" ", name.strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:max_len].strip()


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Write ``data`` to ``target`` via a temp file + ``os.replace``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_new_file_atomically(target: Path, data: bytes) -> None:
    """Atomic write that refuses to replace an existing file."""
    if target.exists():
        raise FileExistsError(str(target))
    atomic_write_bytes(target, data)


def unique_path(directory: Path, stem: str, suffix: str) -> Path:
    """Return ``directory/stem - NNN<suffix>`` that does not exist yet."""
    stem = sanitize_preset_name(stem) or "ToneMatch"
    for index in range(1, 10000):
        candidate = directory / f"{stem} - {index:03d}{suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("Could not find a free file name")
