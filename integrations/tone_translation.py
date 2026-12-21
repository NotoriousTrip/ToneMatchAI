"""Turn a :class:`core.tone_profile.ToneProfile` into an OpenStudio NAM Rack preset.

What it is
----------
Template-based generation. ToneMatch AI does not build a NAM Rack preset
from nothing: it takes a real preset the user saved in OpenStudio's Preset
Library (amp capture, cab IR, profile and every other control as the user set
them) and changes *only* the Graphic EQ properties whose ids, ranges and
storage type were checked against a real OpenStudio 0.1.09 library file:

    eq65Db eq125Db eq250Db eq500Db eq1kDb eq2kDb eq4kDb eq8kDb eq16kDb
    eqHPFHz eqLPFHz eqLevelDb eqEnabled

How it works
------------
1. :func:`profile_to_param_values` converts the profile to those 13 values.
2. Only values that differ from the template are written (through
   :func:`integrations.openstudio_preset.apply_graphic_eq`, with the
   ``eq*LastActiveHz`` helpers left alone), so every other property keeps its
   exact bytes, type and order.
3. :func:`changed_properties` re-checks that nothing outside that list moved;
   generation fails loudly if it did.
4. The edited tree is wrapped in an Import bundle with the JUCE MemoryBlock
   base64 text OpenStudio 0.1.09 requires.

Profile fields without a verified mapping are never guessed at: they are
returned in :attr:`GeneratedPreset.unmapped` for the UI to show.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from core.tone_profile import GRAPHIC_EQ_BANDS_HZ as PROFILE_BANDS, ToneProfile
from integrations.juce_valuetree import ValueTree, write_value_tree
from integrations.openstudio_preset import (
    GRAPHIC_EQ_BANDS_HZ,
    LoadedPreset,
    ParamChange,
    PresetFormatError,
    apply_graphic_eq,
    build_import_bundle,
    save_import_bundle,
)

if tuple(GRAPHIC_EQ_BANDS_HZ) != PROFILE_BANDS:  # pragma: no cover - guards a future edit
    raise ImportError("ToneProfile bands and NAM Rack Graphic EQ bands differ")

HPF_OFF_HZ = 0.0
LPF_OFF_HZ = 24000.0
MAPPED_PARAM_IDS: tuple[str, ...] = (
    *GRAPHIC_EQ_BANDS_HZ.values(), "eqHPFHz", "eqLPFHz", "eqLevelDb", "eqEnabled",
)
# Compressor / Precision Drive ids, with ranges from OpenStudio AudioEngine.cpp (addContinuousParam, fbb1ed0).
DYNAMICS_PARAM_RANGES: dict[str, tuple[float, float]] = {
    "compressorEnabled": (0.0, 1.0),
    "compressorComp": (0.0, 1.0),
    "compressorAttackMs": (0.1, 50.0),
    "compressorReleaseMs": (50.0, 1000.0),
    "compressorMix": (0.0, 1.0),
    "compressorVolumeDb": (-18.0, 18.0),
    "precisionDriveEnabled": (0.0, 1.0),
    "precisionDriveDrive": (0.0, 1.0),
    "precisionDriveBright": (0.0, 1.0),
    "precisionDriveVolumeDb": (-12.0, 12.0),
}
# Ids confirmed on a real Windows apply (saved library file + rack UI). Until an id is listed here it is
# only written when the caller explicitly allows unverified mappings (the verification run itself).
# Verified on Windows, OpenStudio 0.1.09, 2026-12-11: two real applies ("Jamerson title test",
# "Funky Boxstep hybrid test") stored every value exactly in the library file, and the rack's
# PEDALS page showed the same values with the same ranges (sliders "Comp", "Attack", "Release",
# "Mix", "Level", "PD Drive", "PD Bright", "PD Volume"; toggle buttons "Compressor" and
# "Precision Drive"). precisionDriveEnabled was only exercised with the value 0 (off).
VERIFIED_DYNAMICS_PARAMS: frozenset[str] = frozenset({
    "compressorEnabled", "compressorComp", "compressorAttackMs", "compressorReleaseMs", "compressorMix",
    "compressorVolumeDb", "precisionDriveEnabled", "precisionDriveDrive", "precisionDriveBright",
    "precisionDriveVolumeDb",
})

# Profile field -> why it is not mapped (shown to the user verbatim).
UNMAPPED_FIELDS: dict[str, str] = {
    "output_gain_db": "OpenStudio's 'outputTrimDb' has not been verified on a real preset yet, so the template's "
                      "output level is kept.",
}


def profile_to_param_values(profile: ToneProfile) -> dict[str, float]:
    """The 13 verified NAM Rack property values (as OpenStudio stores them)."""
    values = {GRAPHIC_EQ_BANDS_HZ[hz]: float(gain) for hz, gain in profile.graphic_eq.items()}
    values["eqHPFHz"] = HPF_OFF_HZ if profile.hpf_hz is None else float(profile.hpf_hz)
    values["eqLPFHz"] = LPF_OFF_HZ if profile.lpf_hz is None else float(profile.lpf_hz)
    values["eqLevelDb"] = float(profile.level_db)
    values["eqEnabled"] = 1.0 if profile.eq_enabled else 0.0
    return values


def dynamics_param_values(profile: ToneProfile) -> dict[str, float]:
    out: dict[str, float] = {}
    if profile.compressor is not None:
        c = profile.compressor
        out.update({
            "compressorEnabled": 1.0 if c.enabled else 0.0, "compressorComp": c.amount,
            "compressorAttackMs": c.attack_ms, "compressorReleaseMs": c.release_ms,
            "compressorMix": c.mix, "compressorVolumeDb": c.level_db,
        })
    if profile.drive is not None:
        d = profile.drive
        out.update({
            "precisionDriveEnabled": 1.0 if d.enabled else 0.0, "precisionDriveDrive": d.drive,
            "precisionDriveBright": d.bright, "precisionDriveVolumeDb": d.level_db,
        })
    for pid, v in out.items():
        lo, hi = DYNAMICS_PARAM_RANGES[pid]
        if not lo <= v <= hi:
            raise PresetFormatError(f"{pid} {v} is outside {lo}..{hi}")
    return {k: float(v) for k, v in out.items()}


def _same(a: object, b: float) -> bool:
    return isinstance(a, (int, float)) and not isinstance(a, bool) and math.isclose(float(a), b, abs_tol=1e-9)


def changed_properties(before: ValueTree, after: ValueTree) -> list[str]:
    """Names of properties whose serialized bytes differ (or were added/removed/reordered)."""
    out: list[str] = []
    if list(before.properties) != list(after.properties):
        out.append("<property order or set>")
    for name in set(before.properties) | set(after.properties):
        if name not in before.properties or name not in after.properties:
            out.append(name)
            continue
        a = write_value_tree(ValueTree("x", {name: before.properties[name]}))
        b = write_value_tree(ValueTree("x", {name: after.properties[name]}))
        if a != b:
            out.append(name)
    if before.children != after.children or before.type != after.type:
        out.append("<tree structure>")
    return sorted(out)


@dataclass
class UnmappedField:
    name: str
    value: object
    reason: str

    def __str__(self) -> str:
        return f"{self.name} = {self.value!r} was not applied: {self.reason}"


@dataclass
class GeneratedPreset:
    preset_name: str
    bundle: bytes
    tree: ValueTree
    template: LoadedPreset
    requested: dict[str, float]               # all 13 verified ids -> value
    changes: list[ParamChange] = field(default_factory=list)  # only those differing from the template
    unmapped: list[UnmappedField] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    path: Path | None = None

    def save(self, directory: Path) -> Path:
        self.path = save_import_bundle(directory, self.preset_name, self.bundle)
        return self.path

    def summary_lines(self) -> list[str]:
        lines = [f"Template: {self.template.preset_name} ({self.template.source_path.name}, "
                 f"profile {self.template.instrument_profile})"]
        if self.changes:
            lines += [f"  {c.id}: {c.old!r} -> {c.new:g}" + (" (clamped)" if c.clamped else "") for c in self.changes]
        else:
            lines.append("  No EQ value differs from the template.")
        lines += [f"  Unmapped: {u}" for u in self.unmapped]
        lines += [f"  Note: {n}" for n in self.notes]
        return lines


def generate_from_template(
    profile: ToneProfile,
    template: LoadedPreset,
    preset_name: str,
    *,
    now: datetime | None = None,
    allow_unverified_dynamics: bool = False,
) -> GeneratedPreset:
    """Apply ``profile`` to a copy of ``template`` and wrap it for Import.

    Raises :class:`PresetFormatError` (or its subclass
    ``UnsupportedPresetVersion``) when the template cannot be edited safely.
    """
    if template.tree is None:
        raise PresetFormatError(
            "This template has no editable stored payload (an 'Export Current' bundle). Pick a preset saved in "
            "OpenStudio's Preset Library."
        )
    requested = profile_to_param_values(profile)
    differing = {pid: v for pid, v in requested.items() if not _same(template.tree.get(pid), v)}
    missing = [pid for pid in requested if pid not in template.tree.properties]
    if missing:
        raise PresetFormatError(f"Template lacks verified EQ properties {missing}; it cannot be used as a template.")

    bands = {hz: differing[pid] for hz, pid in GRAPHIC_EQ_BANDS_HZ.items() if pid in differing}
    tree, changes = apply_graphic_eq(
        template,
        band_gains_db=bands or None,
        hpf_hz=differing.get("eqHPFHz"),
        lpf_hz=differing.get("eqLPFHz"),
        level_db=differing.get("eqLevelDb"),
        enabled=None if "eqEnabled" not in differing else differing["eqEnabled"] >= 0.5,
        update_last_active=False,
    )
    unmapped_extra: list[UnmappedField] = []
    dyn = dynamics_param_values(profile)
    written_dyn: dict[str, float] = {}
    for pid, value in dyn.items():
        if pid not in VERIFIED_DYNAMICS_PARAMS and not allow_unverified_dynamics:
            unmapped_extra.append(UnmappedField(pid, value, "this mapping has not been verified on a real OpenStudio "
                                                            "apply yet, so the template's value is kept."))
            continue
        old = template.tree.get(pid)
        if not isinstance(old, float):
            raise PresetFormatError(f"Template has no numeric {pid}; it cannot carry this setting.")
        if not _same(old, value):
            tree.set(pid, float(value))
            changes.append(ParamChange(pid, old, float(value), False))
        written_dyn[pid] = float(value)
    requested.update(written_dyn)

    allowed = set(MAPPED_PARAM_IDS) | set(written_dyn)
    stray = [p for p in changed_properties(template.tree, tree) if p not in allowed]
    if stray:
        raise PresetFormatError(f"Internal check failed: properties outside the Graphic EQ changed: {stray}")
    clamped = [c.id for c in changes if c.clamped]
    if clamped:
        raise PresetFormatError(f"Values outside OpenStudio's ranges: {clamped}")

    unmapped = [UnmappedField(name, getattr(profile, name), reason) for name, reason in UNMAPPED_FIELDS.items()]
    unmapped += unmapped_extra
    notes: list[str] = []
    if written_dyn and not set(written_dyn) <= VERIFIED_DYNAMICS_PARAMS:
        notes.append("Compressor/drive values were written with UNVERIFIED mappings (verification run).")
    if template.instrument_profile == "bass":
        notes.append("Bass profile: OpenStudio voices the 65 Hz band as a low shelf (16 kHz is always a high shelf).")
    elif template.instrument_profile == "guitar":
        notes.append("The template uses the Guitar profile, not Bass.")
    if not profile.eq_enabled and any(requested[pid] for pid in GRAPHIC_EQ_BANDS_HZ.values()):
        notes.append("The EQ is switched off, so the band settings are stored but not heard.")

    bundle = build_import_bundle(template, preset_name, tree=tree, notes=f"ToneMatch AI: {profile.describe()}", now=now)
    return GeneratedPreset(preset_name, bundle, tree, template, requested, changes, unmapped, notes)
