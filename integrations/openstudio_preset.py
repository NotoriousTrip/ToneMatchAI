"""Read, validate, wrap and (carefully) edit OpenStudio NAM Rack presets.

What it is
----------
OpenStudio uses the ``.ospreset`` extension for **two different formats**
(verified in OpenStudio source, commit ``fbb1ed0``, Nov 2026):

1. **Library file** - what OpenStudio keeps in its own preset folder
   ``%APPDATA%\\OpenStudio\\Presets\\OpenStudio_NAM_Rack\\<name>.ospreset``.
   It is a binary JUCE ValueTree whose root type is ``OpenStudioNAMRack``
   (``AudioEngine::saveBuiltInFXPreset`` -> ``getTonePresetStateInformation``).

2. **Import/Export bundle** - what the Preset Library's *Import*, *Export
   Current* and per-preset *Export* buttons read and write
   (``NAMRackPanel.tsx`` ``writePresetBundle`` / ``importUserPreset``). It is a
   UTF-8 JSON document::

       {
         "schemaVersion": 1,
         "kind": "openstudio.namRackPreset",
         "app": "OpenStudio",
         "appVersion": "...",                # optional
         "pluginName": "OpenStudio NAM Rack",
         "presetName": "...",
         "exportedAt": "<ISO-8601>",
         "metadata": {folder, tags, notes, exportedAt, ...},
         "state": <one of the two below>
       }

   ``state`` is either ``{"format": "openstudio.ospreset.base64",
   "dataBase64": <form 1 bytes>}`` (exporting a saved library preset), or a
   JSON "portable DSP state" object (exporting the current rack).

How it works
------------
* :func:`load_preset` detects the form, parses it and reports versions and
  referenced NAM/IR files.
* :func:`build_import_bundle` produces a form-2 file OpenStudio's Import
  accepts. For a form-2 input it copies the document and only changes
  ``presetName`` (all unknown fields are kept). For a form-1 input it wraps
  the untouched bytes exactly like OpenStudio's own per-preset Export does.
* :func:`apply_graphic_eq` edits only the source-verified Graphic EQ
  properties of a form-1 tree and refuses DSP versions it has not seen.

Nothing here talks to OpenStudio; see ``openstudio_bridge.py`` for that.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from core.app_paths import sanitize_preset_name, unique_path, write_new_file_atomically
from integrations import juce_base64
from integrations.juce_valuetree import ValueTree, ValueTreeError, read_value_tree, write_value_tree

NAM_RACK_TREE_TYPE = "OpenStudioNAMRack"
NAM_RACK_PLUGIN_NAME = "OpenStudio NAM Rack"
NAM_RACK_PRESET_DIRNAME = "OpenStudio_NAM_Rack"  # pluginName with spaces -> "_"
BUNDLE_KIND = "openstudio.namRackPreset"
BUNDLE_SCHEMA_VERSION = 1
STORED_PAYLOAD_FORMAT = "openstudio.ospreset.base64"
MAX_FILE_BYTES = 4 * 1024 * 1024

# Versions present in the OpenStudio source this module was written against.
# Edits are refused for any other value; plain import is still allowed.
VERIFIED_DSP_VERSIONS = {20}          # OpenStudioNAMRack::currentNAMEffectsDspVersion
VERIFIED_TONE_PRESET_STATE_VERSIONS = {1}
INSTRUMENT_PROFILE = {0: "guitar", 1: "bass"}


class PresetForm(str, Enum):
    LIBRARY_BINARY = "library_binary"        # raw ValueTree (form 1)
    BUNDLE_STORED = "bundle_stored_payload"  # JSON bundle wrapping form 1
    BUNDLE_PORTABLE = "bundle_portable_state"  # JSON bundle with portable DSP state


class PresetFormatError(ValueError):
    """The file is not a NAM Rack preset this application can handle."""


class UnsupportedPresetVersion(PresetFormatError):
    """The preset is valid but newer/older than the verified mapping."""


@dataclass(frozen=True)
class ParamSpec:
    """A NAM Rack parameter whose id, range and unit were read from source.

    Source: ``AudioEngine.cpp`` ``addContinuousParam`` list for the rack and
    ``OpenStudioNAMRack::setStateInformation`` clamps.
    """

    id: str
    minimum: float
    maximum: float
    default: float
    unit: str
    off_value: float | None = None  # sentinel meaning "Off"


GRAPHIC_EQ_BANDS_HZ: dict[int, str] = {
    65: "eq65Db",
    125: "eq125Db",
    250: "eq250Db",
    500: "eq500Db",
    1000: "eq1kDb",
    2000: "eq2kDb",
    4000: "eq4kDb",
    8000: "eq8kDb",
    16000: "eq16kDb",
}

VERIFIED_PARAMS: dict[str, ParamSpec] = {
    **{pid: ParamSpec(pid, -12.0, 12.0, 0.0, "dB") for pid in GRAPHIC_EQ_BANDS_HZ.values()},
    # HPF: 0 = Off, otherwise 20..500 Hz. LPF: 24000 = Off, otherwise 3000..20000 Hz.
    "eqHPFHz": ParamSpec("eqHPFHz", 20.0, 500.0, 0.0, "Hz", off_value=0.0),
    "eqLPFHz": ParamSpec("eqLPFHz", 3000.0, 20000.0, 24000.0, "Hz", off_value=24000.0),
    "eqLevelDb": ParamSpec("eqLevelDb", -12.0, 12.0, 0.0, "dB"),
    "eqEnabled": ParamSpec("eqEnabled", 0.0, 1.0, 0.0, "toggle"),
    "outputTrimDb": ParamSpec("outputTrimDb", -24.0, 24.0, 0.0, "dB"),
}


@dataclass(frozen=True)
class AssetReference:
    role: str          # "amp_capture" | "pedal_capture" | "cabinet_ir"
    path: str
    exists: bool


@dataclass
class LoadedPreset:
    source_path: Path
    form: PresetForm
    preset_name: str
    tree: ValueTree | None = None          # forms 1 and 2-stored
    raw_payload: bytes | None = None       # original form-1 bytes
    bundle: dict[str, Any] | None = None   # forms 2
    warnings: list[str] = field(default_factory=list)

    @property
    def dsp_version(self) -> int | None:
        return _int_or_none(self.tree.get("namEffectsDspVersion")) if self.tree else None

    @property
    def tone_preset_state_version(self) -> int | None:
        return _int_or_none(self.tree.get("tonePresetStateVersion")) if self.tree else None

    @property
    def instrument_profile(self) -> str | None:
        if not self.tree:
            return None
        value = self.tree.get("instrumentProfile")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return "bass" if value >= 0.5 else "guitar"
        return None

    @property
    def is_editable(self) -> bool:
        return (
            self.tree is not None
            and self.dsp_version in VERIFIED_DSP_VERSIONS
            and self.tone_preset_state_version in VERIFIED_TONE_PRESET_STATE_VERSIONS
        )

    def asset_references(self) -> list[AssetReference]:
        refs: list[AssetReference] = []
        if self.tree is not None:
            pairs = (
                ("amp_capture", self.tree.get("ampModelPath")),
                ("pedal_capture", self.tree.get("pedalModelPath")),
                ("cabinet_ir", self.tree.get("cabIRPath")),
            )
            for role, value in pairs:
                if isinstance(value, str) and value.strip():
                    refs.append(AssetReference(role, value, os.path.isfile(value)))
        return refs


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


# ------------------------------------------------------------------ reading
def parse_library_payload(data: bytes) -> ValueTree:
    """Parse form-1 bytes and confirm the root type is ``OpenStudioNAMRack``."""
    try:
        tree = read_value_tree(data)
    except ValueTreeError as exc:
        raise PresetFormatError(f"Not a JUCE ValueTree preset: {exc}") from exc
    if tree.type != NAM_RACK_TREE_TYPE:
        raise PresetFormatError(
            f"This preset belongs to '{tree.type}', not the OpenStudio NAM Rack"
        )
    return tree


def load_preset(path: str | os.PathLike[str]) -> LoadedPreset:
    """Read any NAM Rack ``.ospreset`` (either form). Raises PresetFormatError."""
    p = Path(path)
    if p.suffix.lower() != ".ospreset":
        raise PresetFormatError("NAM Rack preset files use the .ospreset extension")
    if not p.is_file():
        raise PresetFormatError(f"File not found: {p}")
    size = p.stat().st_size
    if size == 0 or size > MAX_FILE_BYTES:
        raise PresetFormatError("Preset file is empty or larger than 4 MB")
    data = p.read_bytes()

    if data.lstrip()[:1] == b"{":
        return _load_bundle(p, data)

    tree = parse_library_payload(data)
    loaded = LoadedPreset(p, PresetForm.LIBRARY_BINARY, sanitize_preset_name(p.stem), tree, data)
    _add_version_warnings(loaded)
    return loaded


def _load_bundle(path: Path, data: bytes) -> LoadedPreset:
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PresetFormatError(f"Preset JSON could not be parsed: {exc}") from exc
    if not isinstance(doc, dict):
        raise PresetFormatError("Preset JSON is not an object")
    # Mirrors normalizePresetBundle(): a kind, when present, must match.
    kind = doc.get("kind")
    if isinstance(kind, str) and kind and kind != BUNDLE_KIND:
        raise PresetFormatError(f"Preset kind '{kind}' is not a NAM Rack bundle")
    state = doc.get("state")
    if not isinstance(state, dict):
        raise PresetFormatError("Preset bundle has no 'state' object")
    name_source = doc.get("presetName") if isinstance(doc.get("presetName"), str) else doc.get("name")
    preset_name = sanitize_preset_name(name_source if isinstance(name_source, str) else "") or sanitize_preset_name(path.stem)

    loaded = LoadedPreset(path, PresetForm.BUNDLE_PORTABLE, preset_name, bundle=doc)
    if not kind:
        loaded.warnings.append("Bundle has no 'kind' field; OpenStudio accepts this but it is unusual.")
    if doc.get("schemaVersion") not in (None, BUNDLE_SCHEMA_VERSION):
        loaded.warnings.append(f"Bundle schemaVersion {doc.get('schemaVersion')} has not been verified.")
    if doc.get("pluginName") not in (None, NAM_RACK_PLUGIN_NAME):
        raise PresetFormatError(f"Bundle pluginName is '{doc.get('pluginName')}', not the NAM Rack")

    if state.get("format") == STORED_PAYLOAD_FORMAT:
        b64 = state.get("dataBase64")
        if not isinstance(b64, str) or not b64:
            raise PresetFormatError("Stored preset payload is empty")
        try:
            # Real OpenStudio 0.1.09 exports use JUCE MemoryBlock encoding
            # ("<size>.<chars>"); standard base64 is still accepted for reading.
            payload = juce_base64.decode(b64) if juce_base64.looks_like_juce(b64) else base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise PresetFormatError("Stored preset payload is not valid base64") from exc
        loaded.form = PresetForm.BUNDLE_STORED
        loaded.tree = parse_library_payload(payload)
        loaded.raw_payload = payload
        _add_version_warnings(loaded)
    else:
        loaded.warnings.append(
            "This bundle stores a portable rack state (from 'Export Current'). It can be "
            "imported as-is, but ToneMatch AI will not edit its parameters until that "
            "format is verified against a real export."
        )
    return loaded


def _add_version_warnings(loaded: LoadedPreset) -> None:
    dsp = loaded.dsp_version
    if dsp is None:
        loaded.warnings.append("Preset has no namEffectsDspVersion; OpenStudio will migrate it.")
    elif dsp not in VERIFIED_DSP_VERSIONS:
        loaded.warnings.append(
            f"NAM effects DSP version {dsp} differs from the verified version(s) "
            f"{sorted(VERIFIED_DSP_VERSIONS)}; import is allowed but editing is disabled."
        )
    if loaded.tone_preset_state_version not in VERIFIED_TONE_PRESET_STATE_VERSIONS:
        loaded.warnings.append("tonePresetStateVersion is missing or unverified; editing is disabled.")
    if loaded.instrument_profile == "guitar":
        loaded.warnings.append("This preset was saved with the Guitar profile, not Bass.")


# ------------------------------------------------------------------ writing
def build_import_bundle(
    loaded: LoadedPreset,
    preset_name: str,
    *,
    tree: ValueTree | None = None,
    notes: str | None = None,
    now: datetime | None = None,
) -> bytes:
    """Return JSON bytes OpenStudio's Preset Library *Import* accepts.

    ``tree`` replaces the stored payload (used after :func:`apply_graphic_eq`);
    otherwise the original bytes are kept untouched.
    """
    name = sanitize_preset_name(preset_name)
    if not name:
        raise PresetFormatError("Preset name is empty after sanitizing")
    now = now or datetime.now(timezone.utc)
    iso = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    ms = int(now.timestamp() * 1000)

    if loaded.form in (PresetForm.BUNDLE_STORED, PresetForm.BUNDLE_PORTABLE):
        doc = json.loads(json.dumps(loaded.bundle))  # deep copy, unknown keys kept
        doc["presetName"] = name
        if tree is not None:
            if loaded.form is not PresetForm.BUNDLE_STORED:
                raise PresetFormatError("Only stored-payload bundles can carry an edited tree")
            doc["state"]["dataBase64"] = juce_base64.encode(write_value_tree(tree))
        if notes:
            meta = doc.setdefault("metadata", {})
            if isinstance(meta, dict):
                meta["notes"] = notes[:500]
    else:
        payload = write_value_tree(tree) if tree is not None else loaded.raw_payload
        if not payload:
            raise PresetFormatError("No preset payload to wrap")
        # Same shape as NAMRackPanel.tsx writePresetBundle() for a stored preset.
        metadata: dict[str, Any] = {"folder": "Studio", "tags": ["ToneMatch AI"], "exportedAt": ms}
        if notes:
            metadata["notes"] = notes[:500]
        doc = {
            "schemaVersion": BUNDLE_SCHEMA_VERSION,
            "kind": BUNDLE_KIND,
            "app": "OpenStudio",
            "pluginName": NAM_RACK_PLUGIN_NAME,
            "presetName": name,
            "exportedAt": iso,
            "metadata": metadata,
            "state": {
                "format": STORED_PAYLOAD_FORMAT,
                # JUCE MemoryBlock text, as in a real 0.1.09 export (not RFC base64).
                "dataBase64": juce_base64.encode(payload),
            },
        }
    return json.dumps(doc, indent=2, ensure_ascii=False).encode("utf-8")


def save_import_bundle(directory: Path, display_stem: str, data: bytes) -> Path:
    """Save a bundle under a unique name (never overwrites)."""
    target = unique_path(directory, display_stem, ".ospreset")
    write_new_file_atomically(target, data)
    return target


# ------------------------------------------------------------------ editing
@dataclass(frozen=True)
class ParamChange:
    id: str
    old: Any
    new: float
    clamped: bool


def _validated(spec: ParamSpec, value: float) -> tuple[float, bool]:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{spec.id}: value must be a finite number")
    if spec.off_value is not None and value == spec.off_value:
        return float(value), False
    clamped = min(spec.maximum, max(spec.minimum, float(value)))
    return clamped, clamped != value


def apply_graphic_eq(
    loaded: LoadedPreset,
    *,
    band_gains_db: dict[int, float] | None = None,
    hpf_hz: float | None = None,
    lpf_hz: float | None = None,
    level_db: float | None = None,
    enabled: bool | None = None,
    update_last_active: bool = True,
) -> tuple[ValueTree, list[ParamChange]]:
    """Return an edited copy of the preset tree plus a change list.

    Only source-verified Graphic EQ ids are touched. Values outside the
    documented range are clamped and reported. Raises
    :class:`UnsupportedPresetVersion` for unverified preset versions.
    With ``update_last_active=False`` the ``eqHPFLastActiveHz`` /
    ``eqLPFLastActiveHz`` helpers are left exactly as in the template.
    """
    if loaded.tree is None:
        raise PresetFormatError("This preset form cannot be edited")
    if not loaded.is_editable:
        raise UnsupportedPresetVersion(
            f"DSP version {loaded.dsp_version} / state version "
            f"{loaded.tone_preset_state_version} is not verified for editing"
        )
    tree = read_value_tree(write_value_tree(loaded.tree))  # deep copy
    changes: list[ParamChange] = []

    def put(pid: str, value: float) -> None:
        spec = VERIFIED_PARAMS[pid]
        new, clamped = _validated(spec, value)
        changes.append(ParamChange(pid, tree.get(pid), new, clamped))
        tree.set(pid, float(new))

    for hz, gain in (band_gains_db or {}).items():
        if hz not in GRAPHIC_EQ_BANDS_HZ:
            raise ValueError(f"{hz} Hz is not one of the nine NAM Rack Graphic EQ bands")
        put(GRAPHIC_EQ_BANDS_HZ[hz], gain)
    if hpf_hz is not None:
        put("eqHPFHz", 0.0 if hpf_hz < 20.0 else hpf_hz)
        if update_last_active and tree.get("eqHPFHz", 0.0) > 0.0:
            tree.set("eqHPFLastActiveHz", float(tree.get("eqHPFHz")))
    if lpf_hz is not None:
        put("eqLPFHz", 24000.0 if lpf_hz >= 22000.0 else lpf_hz)
        if update_last_active and tree.get("eqLPFHz", 24000.0) < 24000.0:
            tree.set("eqLPFLastActiveHz", float(tree.get("eqLPFHz")))
    if level_db is not None:
        put("eqLevelDb", level_db)
    if enabled is not None:
        put("eqEnabled", 1.0 if enabled else 0.0)
    return tree, changes
