"""EQ-only preview: the user's dry sample through an approximation of the Graphic EQ.

This is NOT the NAM rack: no amp capture, cab IR, compressor or drive is
rendered (ToneMatch AI cannot run OpenStudio's DSP). Every label that shows
this audio must say "EQ-only preview, not the full rack".

Filters (RBJ cookbook biquads): 65 Hz low shelf (as in OpenStudio's Bass
profile), 125 Hz-8 kHz peaking (about one octave wide), 16 kHz high shelf,
then HPF/LPF (2nd order) and the EQ level. The output is peak-limited to
-1 dBFS by lowering the whole clip (never boosted), so it cannot get louder
than full scale.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import lfilter

from core.tone_profile import ToneProfile

PREVIEW_LABEL = "EQ-only preview, not the full rack"
MAX_SECONDS = 30.0


def _biquad(kind: str, f0: float, sr: int, gain_db: float = 0.0, q: float = 1.41) -> tuple[np.ndarray, np.ndarray]:
    a_lin = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * min(f0, sr * 0.45) / sr
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2 * q)
    if kind == "peak":
        b = [1 + alpha * a_lin, -2 * cw, 1 - alpha * a_lin]
        a = [1 + alpha / a_lin, -2 * cw, 1 - alpha / a_lin]
    elif kind in ("lowshelf", "highshelf"):
        s = 2 * math.sqrt(a_lin) * alpha
        if kind == "lowshelf":
            b = [a_lin * ((a_lin + 1) - (a_lin - 1) * cw + s), 2 * a_lin * ((a_lin - 1) - (a_lin + 1) * cw),
                 a_lin * ((a_lin + 1) - (a_lin - 1) * cw - s)]
            a = [(a_lin + 1) + (a_lin - 1) * cw + s, -2 * ((a_lin - 1) + (a_lin + 1) * cw),
                 (a_lin + 1) + (a_lin - 1) * cw - s]
        else:
            b = [a_lin * ((a_lin + 1) + (a_lin - 1) * cw + s), -2 * a_lin * ((a_lin - 1) + (a_lin + 1) * cw),
                 a_lin * ((a_lin + 1) + (a_lin - 1) * cw - s)]
            a = [(a_lin + 1) - (a_lin - 1) * cw + s, 2 * ((a_lin - 1) - (a_lin + 1) * cw),
                 (a_lin + 1) - (a_lin - 1) * cw - s]
    elif kind == "hpf":
        b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "lpf":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    else:
        raise ValueError(kind)
    b, a = np.array(b), np.array(a)
    return b / a[0], a / a[0]


def apply_eq(samples: np.ndarray, sr: int, profile: ToneProfile) -> np.ndarray:
    y = np.asarray(samples, dtype=np.float64)
    if profile.eq_enabled:
        bands = sorted(profile.graphic_eq.items())
        for i, (hz, g) in enumerate(bands):
            if g == 0:
                continue
            kind = "lowshelf" if i == 0 else "highshelf" if i == len(bands) - 1 else "peak"
            b, a = _biquad(kind, hz, sr, g, q=0.707 if kind != "peak" else 1.41)
            y = lfilter(b, a, y)
        if profile.hpf_hz:
            y = lfilter(*_biquad("hpf", profile.hpf_hz, sr, q=0.707), y)
        if profile.lpf_hz:
            y = lfilter(*_biquad("lpf", profile.lpf_hz, sr, q=0.707), y)
        y = y * 10 ** (profile.level_db / 20)
    return y


def render_preview(sample: Path, profile: ToneProfile, out: Path, *, max_seconds: float = MAX_SECONDS) -> Path:
    from core.audio_loader import load_audio

    clip = load_audio(sample, 0, None)
    x = clip.samples[: int(max_seconds * clip.sr)]
    y = apply_eq(x, clip.sr, profile)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    limit = 10 ** (-1 / 20)
    if peak > limit:
        y = y * (limit / peak)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(out, y.astype(np.float32), clip.sr, subtype="PCM_16")
    return out


def render_section(song: Path, start_s: float | None, end_s: float | None, out: Path) -> Path:
    """The chosen song section as a WAV (the source audio, unprocessed)."""
    from core.audio_loader import load_audio

    clip = load_audio(song, start_s, end_s, mono=False)
    data = clip.samples.T if clip.samples.ndim == 2 else clip.samples
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(out, np.asarray(data, dtype=np.float32), clip.sr, subtype="PCM_16")
    return out
