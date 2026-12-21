"""Measure a bass signal in the terms the NAM Rack Graphic EQ understands.

What it is
----------
:func:`analyze` takes mono audio (a separated bass stem, or the user's dry
bass sample) and returns :class:`ToneAnalysis`:

* energy in the nine Graphic EQ bands (65 Hz ... 16 kHz, one octave wide
  around each centre), in dB relative to the signal's total energy, so two
  recordings at different volumes compare fairly;
* spectral centroid and 85 % roll-off;
* crest factor and dynamic range;
* attack and sustain *estimates*, and compression/distortion *guesses*
  (labelled as estimates: a stem or a short sample cannot prove them).

How it works
------------
1. A gate keeps only frames with notes playing (frame RMS above both -55 dBFS
   and 35 dB below the loudest frames), so silence and breaks do not dilute the
   spectrum.
2. The gated audio is RMS-normalised to -20 dBFS.
3. A Hann-window STFT (4096 points, hop 1024) is averaged over the active
   frames and summed into the octave bands.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from core.tone_profile import GRAPHIC_EQ_BANDS_HZ

N_FFT = 4096
HOP = 1024
GATE_FLOOR_DBFS = -55.0
GATE_BELOW_PEAK_DB = 35.0
NORMALISE_DBFS = -20.0
MIN_ACTIVE_SECONDS = 1.0
EPS = 1e-12


class AnalysisError(ValueError):
    """Audio is unusable for analysis; the message is meant for the user."""


def band_edges(center_hz: float, sr: int) -> tuple[float, float]:
    lo, hi = center_hz / math.sqrt(2), center_hz * math.sqrt(2)
    return lo, min(hi, sr / 2)


@dataclass
class ToneAnalysis:
    band_db: dict[int, float]          # band centre -> dB relative to total energy
    centroid_hz: float
    rolloff_hz: float
    crest_factor_db: float
    dynamic_range_db: float
    attack_ms_estimate: float | None
    sustain_ms_estimate: float | None
    compression_guess: str
    distortion_guess: str
    active_seconds: float
    active_fraction: float
    warnings: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        bands = ", ".join(f"{hz if hz < 1000 else f'{hz // 1000}k'} {db:+.1f}" for hz, db in self.band_db.items())
        return [
            f"Band energy (dB re total): {bands}",
            f"Centroid {self.centroid_hz:.0f} Hz, roll-off {self.rolloff_hz:.0f} Hz, crest {self.crest_factor_db:.1f} dB, "
            f"dynamic range {self.dynamic_range_db:.1f} dB",
            f"Attack ≈ {self._ms(self.attack_ms_estimate)}, sustain ≈ {self._ms(self.sustain_ms_estimate)} (estimates)",
            f"Compression: {self.compression_guess} (estimate). Distortion: {self.distortion_guess} (estimate).",
            f"Analysed {self.active_seconds:.1f} s of playing ({self.active_fraction:.0%} of the section).",
        ]

    @staticmethod
    def _ms(v: float | None) -> str:
        return "n/a" if v is None else f"{v:.0f} ms"


def _frame_rms(x: np.ndarray) -> np.ndarray:
    n = 1 + max(0, (len(x) - N_FFT) // HOP)
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    frames = x[np.minimum(idx, len(x) - 1)]
    return np.sqrt(np.mean(frames**2, axis=1) + EPS)


def _db(v: float | np.ndarray) -> float | np.ndarray:
    return 20 * np.log10(np.maximum(v, EPS))


def analyze(samples: np.ndarray, sr: int) -> ToneAnalysis:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1:
        x = x.mean(axis=0)
    if len(x) < N_FFT * 2:
        raise AnalysisError("The audio is too short to analyse (needs at least ~0.2 s).")
    if not np.all(np.isfinite(x)):
        raise AnalysisError("The audio contains invalid samples.")

    rms = _frame_rms(x)
    rms_db = _db(rms)
    loud = float(np.percentile(rms_db, 95))
    threshold = max(GATE_FLOOR_DBFS, loud - GATE_BELOW_PEAK_DB)
    active = rms_db > threshold
    active_seconds = float(active.sum()) * HOP / sr
    if active_seconds < MIN_ACTIVE_SECONDS:
        raise AnalysisError(
            f"Only {active_seconds:.1f} s of playing was found above the noise gate; the section is silent or too quiet."
        )

    # Loudness normalisation on the active part.
    active_rms = float(np.sqrt(np.mean(rms[active] ** 2)))
    x = x * (10 ** (NORMALISE_DBFS / 20) / active_rms)

    # Averaged power spectrum over active frames.
    window = np.hanning(N_FFT)
    starts = np.flatnonzero(active) * HOP
    starts = starts[starts + N_FFT <= len(x)]
    if len(starts) == 0:
        raise AnalysisError("Not enough continuous playing to analyse.")
    power = np.zeros(N_FFT // 2 + 1)
    for chunk in np.array_split(starts, max(1, len(starts) // 256)):
        frames = np.stack([x[s:s + N_FFT] for s in chunk]) * window
        power += (np.abs(np.fft.rfft(frames, axis=1)) ** 2).sum(axis=0)
    power /= len(starts)
    freqs = np.fft.rfftfreq(N_FFT, 1 / sr)
    total = float(power[freqs >= 20].sum()) + EPS

    band_db: dict[int, float] = {}
    for hz in GRAPHIC_EQ_BANDS_HZ:
        lo, hi = band_edges(hz, sr)
        e = float(power[(freqs >= lo) & (freqs < hi)].sum()) if lo < sr / 2 else 0.0
        band_db[hz] = round(10 * math.log10(e / total + EPS), 2)

    audible = freqs >= 20
    centroid = float((freqs[audible] * power[audible]).sum() / total)
    cum = np.cumsum(power[audible])
    rolloff = float(freqs[audible][np.searchsorted(cum, 0.85 * cum[-1])])

    xa = np.concatenate([x[s:s + HOP] for s in np.flatnonzero(active) * HOP if s < len(x)])
    crest = float(_db(np.max(np.abs(xa))) - _db(np.sqrt(np.mean(xa**2))))
    dyn = float(np.percentile(rms_db[active], 95) - np.percentile(rms_db[active], 10))
    attack, sustain = _envelope_estimates(rms_db, active, sr)

    warnings: list[str] = []
    if active.mean() < 0.3:
        warnings.append("Most of the section is silent; choose a section where the bass plays continuously.")
    if band_db[65] < -40 and band_db[125] < -40:
        warnings.append("Very little low-frequency energy: is this really a bass signal?")
    compression = ("likely heavily compressed" if crest < 9 else
                   "likely moderately compressed" if crest < 13 else "little compression evident")
    hi_share = 10 ** (band_db[4000] / 10) + 10 ** (band_db[8000] / 10)
    distortion = ("possible drive/distortion (strong upper harmonics)" if hi_share > 0.05 and centroid > 900
                  else "mostly clean")
    return ToneAnalysis(band_db, centroid, rolloff, crest, dyn, attack, sustain, compression, distortion,
                        active_seconds, float(active.mean()), warnings)


def _envelope_estimates(rms_db: np.ndarray, active: np.ndarray, sr: int) -> tuple[float | None, float | None]:
    """Median rise time (onset -> local peak) and decay time (peak -> -10 dB)."""
    frame_ms = HOP / sr * 1000
    rises = np.flatnonzero(np.diff(rms_db) > 6.0)  # sudden jumps = note onsets
    attacks, sustains = [], []
    last = -10
    for i in rises:
        if i - last < 4 or not active[min(i + 1, len(active) - 1)]:
            continue
        last = i
        seg = rms_db[i:i + 20]
        if len(seg) < 3:
            continue
        p = int(np.argmax(seg))
        attacks.append(p * frame_ms)
        tail = rms_db[i + p:i + p + 200]
        below = np.flatnonzero(tail < tail[0] - 10.0)
        if len(below):
            sustains.append(below[0] * frame_ms)
    att = float(np.median(attacks)) if attacks else None
    sus = float(np.median(sustains)) if sustains else None
    return att, sus
