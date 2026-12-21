"""ToneMatch AI's own, application-internal description of a tone.

What it is
----------
A small, validated (pydantic) model that later phases (audio analysis, AI
matching) will fill in. It knows nothing about OpenStudio: translating it
into a NAM Rack preset is done in ``integrations/tone_translation.py``, which
maps only fields that have been verified against a real preset and reports
every other field as *unmapped*.

Phase 2 holds only the post-cab Graphic EQ plus an output gain:

* ``graphic_eq`` - gain in dB for each of the nine bands
  (65, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz), -12..+12.
* ``hpf_hz`` - high-pass corner, ``None`` = Off, otherwise 20..500 Hz.
* ``lpf_hz`` - low-pass corner, ``None`` = Off, otherwise 3000..20000 Hz.
* ``level_db`` - EQ output level, -12..+12 dB.
* ``eq_enabled`` - whether the Graphic EQ is switched on.
* ``output_gain_db`` - overall output gain, -24..+24 dB. Not mapped yet.
"""
from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, field_validator

GRAPHIC_EQ_BANDS_HZ: tuple[int, ...] = (65, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
BAND_LABELS: dict[int, str] = {
    65: "65", 125: "125", 250: "250", 500: "500", 1000: "1k",
    2000: "2k", 4000: "4k", 8000: "8k", 16000: "16k",
}
EQ_GAIN_RANGE_DB = (-12.0, 12.0)
HPF_RANGE_HZ = (20.0, 500.0)
LPF_RANGE_HZ = (3000.0, 20000.0)
LEVEL_RANGE_DB = (-12.0, 12.0)
OUTPUT_GAIN_RANGE_DB = (-24.0, 24.0)


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return 0.0 if value == 0 else float(value)  # never store -0.0


def _in_range(value: float, bounds: tuple[float, float], name: str) -> float:
    value = _finite(value, name)
    lo, hi = bounds
    if not lo <= value <= hi:
        raise ValueError(f"{name} {value:g} is outside {lo:g}..{hi:g}")
    return value


class CompressorSettings(BaseModel):
    """NAM Rack compressor pedal. Ranges from OpenStudio AudioEngine.cpp addContinuousParam."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    enabled: bool = False
    amount: float = Field(0.35, ge=0.0, le=1.0)          # compressorComp
    attack_ms: float = Field(20.0, ge=0.1, le=50.0)     # compressorAttackMs
    release_ms: float = Field(150.0, ge=50.0, le=1000.0)  # compressorReleaseMs
    mix: float = Field(0.65, ge=0.0, le=1.0)            # compressorMix
    level_db: float = Field(0.0, ge=-18.0, le=18.0)     # compressorVolumeDb


class DriveSettings(BaseModel):
    """NAM Rack Precision Drive pedal (source ranges; the 'chaos' distortion is not mapped)."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    enabled: bool = False
    drive: float = Field(0.3, ge=0.0, le=1.0)           # precisionDriveDrive
    bright: float = Field(0.5, ge=0.0, le=1.0)          # precisionDriveBright
    level_db: float = Field(0.0, ge=-12.0, le=12.0)     # precisionDriveVolumeDb (template default is +9 dB!)


class ToneProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    graphic_eq: dict[int, float] = Field(default_factory=lambda: {hz: 0.0 for hz in GRAPHIC_EQ_BANDS_HZ})
    hpf_hz: float | None = None
    lpf_hz: float | None = None
    level_db: float = 0.0
    eq_enabled: bool = True
    output_gain_db: float = 0.0
    compressor: CompressorSettings | None = None  # None = keep the template's compressor
    drive: DriveSettings | None = None            # None = keep the template's drive

    @field_validator("graphic_eq")
    @classmethod
    def _check_bands(cls, bands: dict[int, float]) -> dict[int, float]:
        unknown = sorted(set(bands) - set(GRAPHIC_EQ_BANDS_HZ))
        if unknown:
            raise ValueError(f"Unknown Graphic EQ band(s) {unknown}; allowed: {list(GRAPHIC_EQ_BANDS_HZ)}")
        # A full description: bands not given are flat (0 dB).
        return {hz: _in_range(float(bands.get(hz, 0.0)), EQ_GAIN_RANGE_DB, f"{hz} Hz gain")
                for hz in GRAPHIC_EQ_BANDS_HZ}

    @field_validator("hpf_hz")
    @classmethod
    def _check_hpf(cls, v: float | None) -> float | None:
        return None if v is None else _in_range(v, HPF_RANGE_HZ, "HPF")

    @field_validator("lpf_hz")
    @classmethod
    def _check_lpf(cls, v: float | None) -> float | None:
        return None if v is None else _in_range(v, LPF_RANGE_HZ, "LPF")

    @field_validator("level_db")
    @classmethod
    def _check_level(cls, v: float) -> float:
        return _in_range(v, LEVEL_RANGE_DB, "EQ level")

    @field_validator("output_gain_db")
    @classmethod
    def _check_output(cls, v: float) -> float:
        return _in_range(v, OUTPUT_GAIN_RANGE_DB, "Output gain")

    @classmethod
    def flat(cls) -> "ToneProfile":
        return cls()

    def describe(self) -> str:
        bands = ", ".join(f"{BAND_LABELS[hz]} {g:+.1f}" for hz, g in self.graphic_eq.items() if g)
        parts = [f"EQ {'on' if self.eq_enabled else 'off'}", bands or "all bands flat"]
        parts.append(f"HPF {self.hpf_hz:g} Hz" if self.hpf_hz is not None else "HPF off")
        parts.append(f"LPF {self.lpf_hz:g} Hz" if self.lpf_hz is not None else "LPF off")
        parts.append(f"level {self.level_db:+.1f} dB")
        if self.compressor is not None:
            c = self.compressor
            parts.append(f"compressor {'on' if c.enabled else 'off'} (amount {c.amount:.2f}, attack {c.attack_ms:g} ms, "
                         f"release {c.release_ms:g} ms, mix {c.mix:.2f}, level {c.level_db:+.1f} dB)")
        if self.drive is not None:
            d = self.drive
            parts.append(f"drive {'on' if d.enabled else 'off'} (drive {d.drive:.2f}, bright {d.bright:.2f}, "
                         f"level {d.level_db:+.1f} dB)")
        return "; ".join(parts)
