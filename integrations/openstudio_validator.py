"""Independent, file-based checks that OpenStudio really imported a preset.

What it is
----------
UI text alone is not enough proof, so after an import ToneMatch AI also
looks at OpenStudio's own preset library on disk.

How it works
------------
OpenStudio's Import (``NAMRackPanel.tsx`` ``importUserPreset``) does, in order:

1. ``saveBuiltInFXPresetData`` -> writes ``<library>/<name>.ospreset``
   (binary ValueTree, form 1) for stored-payload bundles, or
   ``saveBuiltInFXPreset`` after applying a portable state.
2. ``loadBuiltInFXPreset`` -> applies it to the rack and verifies readback.
3. Writes ``<name>.ospreset.metadata.json`` whose ``metadata.sourcePath`` is
   the imported file's path and ``importedAt`` the import time.
4. Rolls everything back (deleting the library file) if any step fails.

So the file existing, parsing as an ``OpenStudioNAMRack`` tree and having a
sidecar pointing at *our* file is strong evidence that the import finished.
Combined with the rack's "current preset" readback from the UI, the bridge
can report "Preset Applied" honestly.
"""
from __future__ import annotations

import glob
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from integrations.juce_valuetree import ValueTree
from integrations.openstudio_preset import (
    GRAPHIC_EQ_BANDS_HZ,
    NAM_RACK_PRESET_DIRNAME,
    PresetFormatError,
    parse_library_payload,
)

MSIX_PACKAGE_PREFIX = "SouravDas.OpenStudio_"  # packaging/msix/AppxManifest.xml.in Identity Name


def candidate_library_dirs(env: dict[str, str] | None = None) -> list[Path]:
    """Directories where OpenStudio may keep NAM Rack library presets.

    * Installer build: ``%APPDATA%\\OpenStudio\\Presets\\OpenStudio_NAM_Rack``
      (``AppPaths::applicationData()`` + ``getPersistentBuiltInPresetsDir``).
    * Microsoft Store (MSIX) build: Windows may redirect AppData writes to
      ``%LOCALAPPDATA%\\Packages\\SouravDas.OpenStudio_*\\LocalCache\\Roaming``.
      This redirect is a Windows packaging behaviour, not verified on a real
      Store install yet, so both are checked.
    """
    env = env if env is not None else dict(os.environ)
    dirs: list[Path] = []
    appdata = env.get("APPDATA")
    if appdata:
        dirs.append(Path(appdata) / "OpenStudio" / "Presets" / NAM_RACK_PRESET_DIRNAME)
    local = env.get("LOCALAPPDATA")
    if local:
        pattern = str(Path(local) / "Packages" / f"{MSIX_PACKAGE_PREFIX}*" / "LocalCache" / "Roaming")
        for root in sorted(glob.glob(pattern)):
            dirs.append(Path(root) / "OpenStudio" / "Presets" / NAM_RACK_PRESET_DIRNAME)
    return dirs


def find_library_preset(name: str, dirs: list[Path]) -> Path | None:
    """Case-insensitive lookup, like ``findBuiltInPresetFileInDirectory``."""
    wanted = name.casefold()
    for directory in dirs:
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            if entry.suffix.lower() == ".ospreset" and entry.stem.casefold() == wanted:
                return entry
    return None


def library_names(dirs: list[Path]) -> set[str]:
    names: set[str] = set()
    for directory in dirs:
        if directory.is_dir():
            names.update(p.stem.casefold() for p in directory.glob("*.ospreset"))
    return names


@dataclass
class LibraryVerification:
    found: bool = False
    library_path: Path | None = None
    parsed: bool = False
    sidecar_matches_source: bool | None = None
    mismatched_params: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    stored_tree: ValueTree | None = None

    @property
    def ok(self) -> bool:
        # OpenStudio writes the sidecar before it shows "Imported <name>", so it must exist.
        return self.found and self.parsed and self.sidecar_matches_source is True and not self.mismatched_params


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def verify_library_import(
    preset_name: str,
    imported_file: Path,
    dirs: list[Path],
    expected_tree: ValueTree | None = None,
) -> LibraryVerification:
    result = LibraryVerification()
    path = find_library_preset(preset_name, dirs)
    if path is None:
        result.problems.append("OpenStudio's preset library does not contain the imported preset.")
        return result
    result.found, result.library_path = True, path
    try:
        tree = parse_library_payload(path.read_bytes())
        result.parsed = True
        result.stored_tree = tree
    except (OSError, PresetFormatError) as exc:
        result.problems.append(f"Library file could not be parsed: {exc}")
        return result

    sidecar = Path(str(path) + ".metadata.json")
    if sidecar.is_file():
        try:
            doc = json.loads(sidecar.read_text(encoding="utf-8"))
            meta = doc.get("metadata", doc) if isinstance(doc, dict) else {}
            source = meta.get("sourcePath") if isinstance(meta, dict) else None
            result.sidecar_matches_source = isinstance(source, str) and _norm(source) == _norm(str(imported_file))
            if not result.sidecar_matches_source:
                result.problems.append("Library metadata points at a different source file.")
        except (OSError, ValueError) as exc:
            result.problems.append(f"Metadata sidecar unreadable: {exc}")
    else:
        result.problems.append("No metadata sidecar yet (OpenStudio writes it at the end of Import).")

    if expected_tree is not None:
        for pid in list(GRAPHIC_EQ_BANDS_HZ.values()) + ["eqLevelDb", "eqEnabled", "eqHPFHz", "eqLPFHz"]:
            want, got = expected_tree.get(pid), tree.get(pid)
            if isinstance(want, (int, float)) and not isinstance(want, bool):
                if not isinstance(got, (int, float)) or not math.isclose(float(want), float(got), abs_tol=1e-3):
                    result.mismatched_params.append(f"{pid}: expected {want}, OpenStudio stored {got}")
    return result


# ------------------------------------------------------------- value checks
@dataclass(frozen=True)
class ValueCheck:
    """One requested value compared with what was read back."""

    param: str
    requested: float
    actual: float | None      # None = could not be read
    source: str               # "library file" | "rack UI"
    tolerance: float = 1e-3

    @property
    def readable(self) -> bool:
        return self.actual is not None

    @property
    def ok(self) -> bool:
        return self.actual is not None and math.isclose(self.requested, self.actual, abs_tol=self.tolerance)

    def __str__(self) -> str:
        if self.actual is None:
            return f"{self.param}: requested {self.requested:g}, not readable from the {self.source}"
        mark = "OK" if self.ok else "MISMATCH"
        return f"{self.param}: requested {self.requested:g}, {self.source} has {self.actual:g} [{mark}]"


def compare_stored_values(requested: dict[str, float], stored: ValueTree) -> list[ValueCheck]:
    """Compare requested NAM Rack values with OpenStudio's stored library tree."""
    out = []
    for pid, want in requested.items():
        got = stored.get(pid)
        actual = float(got) if isinstance(got, (int, float)) and not isinstance(got, bool) else None
        out.append(ValueCheck(pid, float(want), actual, "library file"))
    return out


def other_property_differences(expected: ValueTree, stored: ValueTree, ignore: set[str]) -> list[str]:
    """Properties OpenStudio stored differently from what was sent (informational).

    OpenStudio canonicalises presets on load/save, so a few differences can be
    normal; they are reported, not treated as failures.
    """
    out = []
    for name in sorted(set(expected.properties) | set(stored.properties)):
        if name in ignore:
            continue
        if name not in stored.properties:
            out.append(f"{name}: dropped by OpenStudio")
        elif name not in expected.properties:
            out.append(f"{name}: added by OpenStudio")
        else:
            a, b = expected.properties[name], stored.properties[name]
            same = (
                math.isclose(float(a), float(b), abs_tol=1e-6)
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
                else a == b
            )
            if not same:
                out.append(f"{name}: sent {_short(a)}, stored {_short(b)}")
    return out


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


# --------------------------------------------------- rack UI (UIA) readback
# Slider names in the NAM Rack's EQ page, matched loosely because they are
# WebView2 aria-labels that have not been confirmed for every control yet.
_UI_PATTERNS: dict[str, str] = {
    "eq65Db": r"(?<![0-9])65(?![0-9])",
    "eq125Db": r"(?<![0-9])125(?![0-9])",
    "eq250Db": r"(?<![0-9])250(?![0-9])",
    "eq500Db": r"(?<![0-9])500(?![0-9])",
    "eq1kDb": r"(?<![0-9.])(1\s?k|1000)(?![0-9])",
    "eq2kDb": r"(?<![0-9.])(2\s?k|2000)(?![0-9])",
    "eq4kDb": r"(?<![0-9.])(4\s?k|4000)(?![0-9])",
    "eq8kDb": r"(?<![0-9.])(8\s?k|8000)(?![0-9])",
    "eq16kDb": r"(?<![0-9.])(16\s?k|16000)(?![0-9])",
    "eqHPFHz": r"\b(hpf|high[- ]?pass|low[- ]?cut)\b",
    "eqLPFHz": r"\b(lpf|low[- ]?pass|high[- ]?cut)\b",
    # 0.1.09 EQ page (seen 2026-12-11): "High-pass filter", "Low-pass filter", "Output level", "65 Hz".."16 kHz".
    "eqLevelDb": r"^\s*((eq|output)\s+)?level\s*$|\beq (output|gain|volume)\b",
    "eqEnabled": r"^EQ Power$",
}


@dataclass(frozen=True)
class SliderReading:
    name: str
    value: float
    minimum: float
    maximum: float


def match_eq_sliders(readings: list[SliderReading]) -> dict[str, SliderReading]:
    """Map visible rack sliders to Graphic EQ ids; ambiguous names are skipped."""
    import re

    out: dict[str, SliderReading] = {}
    for pid, pattern in _UI_PATTERNS.items():
        hits = [r for r in readings if re.search(pattern, r.name, re.IGNORECASE)]
        if pid.startswith("eq") and pid.endswith("Db") and pid != "eqLevelDb":
            # band sliders must look like -12..+12 dB controls
            hits = [r for r in hits if r.minimum <= -11.9 and r.maximum >= 11.9]
        if pid == "eqLevelDb":
            hits = [r for r in hits if not re.search(r"input|gate|doubler|mix", r.name, re.IGNORECASE)]
        if len(hits) == 1:
            out[pid] = hits[0]
    return out


def compare_ui_values(requested: dict[str, float], readings: list[SliderReading]) -> list[ValueCheck]:
    matched = match_eq_sliders(readings)
    out = []
    for pid, want in requested.items():
        r = matched.get(pid)
        out.append(ValueCheck(pid, float(want), None if r is None else float(r.value), "rack UI", tolerance=0.05))
    return out
