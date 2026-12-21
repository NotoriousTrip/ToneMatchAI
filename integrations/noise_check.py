"""Compare a tone with its template before it is written: never louder, and no surprise gain.

* :func:`limit_to_template` lowers the EQ, compressor and drive levels to the template's loudness.
* :func:`noise_check` is the short summary shown before Apply.

The template's own gain controls (input, amp, output, fuzz, distortion) are only reported. ToneMatch AI never
writes them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from core.capture_manager import CaptureError, read_nam_metadata
from core.tone_profile import LEVEL_RANGE_DB, ToneProfile
from core.tone_safety import NO_BOOST_HZ, floor_half, net_eq_db
from integrations.openstudio_preset import GRAPHIC_EQ_BANDS_HZ, LoadedPreset

_DRIVEN_NAME = re.compile(r"hi(gh)?[ _-]?gain|distort|overdriv|drive|dirt|crunch|fuzz|metal", re.I)
_DIRT_SWITCHES = {"precisionDriveEnabled": "Precision Drive", "chaosEnabled": "Distortion", "fuzzEnabled": "Fuzz"}
_GAINS = {"inputTrimDb": "Input", "ampGainDb": "Amp gain", "ampOutputDb": "Amp output", "outputTrimDb": "Output"}


def _num(tpl: LoadedPreset, pid: str, default: float = 0.0) -> float:
    v = tpl.tree.get(pid, default) if tpl.tree is not None else default
    return float(v) if isinstance(v, (int, float)) else default


def template_net_db(tpl: LoadedPreset) -> float:
    if _num(tpl, "eqEnabled") < 0.5:
        return 0.0
    hpf, lpf = _num(tpl, "eqHPFHz"), _num(tpl, "eqLPFHz", 24000.0)
    return net_eq_db({hz: _num(tpl, pid) for hz, pid in GRAPHIC_EQ_BANDS_HZ.items()}, _num(tpl, "eqLevelDb"),
                     hpf_hz=hpf if hpf >= 20 else None, lpf_hz=lpf if lpf <= 20000 else None)


def profile_net_db(p: ToneProfile) -> float:
    return net_eq_db(p.graphic_eq, p.level_db, hpf_hz=p.hpf_hz, lpf_hz=p.lpf_hz) if p.eq_enabled else 0.0


def limit_to_template(p: ToneProfile, tpl: LoadedPreset) -> tuple[ToneProfile, list[str]]:
    """``p`` with its levels lowered (never raised) so it is on average no louder than the template."""
    if tpl.tree is None:
        return p, []
    p, notes = p.model_copy(deep=True), []
    if p.eq_enabled:
        over = profile_net_db(p) - template_net_db(tpl)
        if over > 0.01:
            level = max(LEVEL_RANGE_DB[0], floor_half(p.level_db - over))
            if level < p.level_db:
                notes.append(f"EQ level lowered from {p.level_db:+.1f} to {level:+.1f} dB, so the tone is not louder "
                             "than your template.")
                p.level_db = level
    for part, pid, label in ((p.compressor, "compressorVolumeDb", "Compressor"),
                             (p.drive, "precisionDriveVolumeDb", "Drive")):
        top = _num(tpl, pid)
        if part is not None and part.level_db > top:
            notes.append(f"{label} level lowered from {part.level_db:+.1f} to {top:+.1f} dB (your template's level).")
            part.level_db = top
    return p, notes


def _capture_is_driven(tpl: LoadedPreset) -> str | None:
    path = tpl.tree.get("ampModelPath") if tpl.tree is not None else None
    if not isinstance(path, str) or not path.strip():
        return None
    name, tone = re.split(r"[\\/]", path)[-1], ""
    try:
        tone = str(read_nam_metadata(Path(path)).get("tone") or "")
    except (OSError, CaptureError):
        pass  # missing or unreadable file: judge by the name only
    return name if _DRIVEN_NAME.search(f"{name} {tone}") else None


@dataclass
class NoiseCheck:
    drive_on: bool
    compressor_on: bool
    net_eq_db: float
    template_net_db: float
    warnings: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"Drive: {'ON' if self.drive_on else 'off'}", f"Compressor: {'ON' if self.compressor_on else 'off'}",
               f"Net EQ gain: {self.net_eq_db:+.1f} dB (your template: {self.template_net_db:+.1f} dB)"]
        return out + [f"⚠ {w}" for w in self.warnings]


def noise_check(p: ToneProfile, tpl: LoadedPreset) -> NoiseCheck:
    drive = p.drive.enabled if p.drive is not None else _num(tpl, "precisionDriveEnabled") >= 0.5
    comp = p.compressor.enabled if p.compressor is not None else _num(tpl, "compressorEnabled") >= 0.5
    nc = NoiseCheck(drive, comp, profile_net_db(p), template_net_db(tpl))
    if drive:
        nc.warnings.append("Drive adds distortion. If you hear static while playing, switch it off first.")
    if p.eq_enabled and any(p.graphic_eq[hz] > 0 for hz in NO_BOOST_HZ):
        nc.warnings.append("Boosts at 4 kHz and above make hiss and static louder.")
    if nc.net_eq_db > nc.template_net_db + 0.05:
        nc.warnings.append("This tone is louder than your template.")
    for pid, label in _DIRT_SWITCHES.items():
        if _num(tpl, pid) >= 0.5:
            off = pid == "precisionDriveEnabled" and not drive
            nc.warnings.append(f"Your template has {label} switched on" + (" (this tone switches it off)." if off
                                                                           else ". It stays on."))
    for pid, label in _GAINS.items():
        if _num(tpl, pid) > 0:
            nc.warnings.append(f"Your template raises {label} by {_num(tpl, pid):+.1f} dB. Lower it in the rack if you "
                               "hear distortion.")
    if name := _capture_is_driven(tpl):
        nc.warnings.append(f"The template's amp capture looks high-gain ({name}). Try a clean one if you hear static.")
    return nc
