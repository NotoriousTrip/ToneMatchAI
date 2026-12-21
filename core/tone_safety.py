"""Limits that keep a suggested tone from distorting or getting louder.

Why it exists: in 0.1.0 a genre or gear hint alone could switch the drive and compressor on, both of which push
the amp capture harder, and the EQ level could be raised. On a hot input that is heard as "static" while playing.

* :func:`safe_gains` - no boosts at 4/8/16 kHz, at most +4 dB elsewhere (cuts are kept).
* :func:`compensating_level` - an EQ level, never above 0 dB, that cancels the average boost.
* :func:`net_eq_db` - average level change of an EQ on a bass signal (an estimate, not a peak guarantee).
* :func:`measure_level` - is a recording clipped or too hot?
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from core.tone_profile import GRAPHIC_EQ_BANDS_HZ

MAX_BOOST_DB = 4.0
NO_BOOST_HZ = (4000, 8000, 16000)
MIN_LEVEL_DB = -12.0
HOT_PEAK_DBFS = -3.0
CLIP_PEAK_DBFS = -0.1
INPUT_ADVICE = "turn down the JOYO USB/OTG volume or the rack Input"

# Typical share of energy per band for a bass (dB), used when no recording has been measured.
TYPICAL_BASS_DB: dict[int, float] = {65: -5.0, 125: -3.0, 250: -5.0, 500: -10.0, 1000: -16.0, 2000: -22.0,
                                     4000: -30.0, 8000: -40.0, 16000: -55.0}


def safe_gains(gains: dict[int, float]) -> dict[int, float]:
    return {hz: min(g, 0.0 if hz in NO_BOOST_HZ else MAX_BOOST_DB) for hz, g in gains.items()}


def net_eq_db(gains: dict[int, float], level_db: float = 0.0, band_db: dict[int, float] | None = None,
              hpf_hz: float | None = None, lpf_hz: float | None = None) -> float:
    """Average level change (dB) of bands + filters + level, weighted by a bass's energy per band."""
    before = after = 0.0
    for hz in GRAPHIC_EQ_BANDS_HZ:
        e = 10 ** ((band_db or TYPICAL_BASS_DB)[hz] / 10)
        before += e
        e *= 10 ** (gains.get(hz, 0.0) / 10)
        if hpf_hz:
            e /= 1 + (hpf_hz / hz) ** 4
        if lpf_hz:
            e /= 1 + (hz / lpf_hz) ** 4
        after += e
    return 10 * math.log10(after / before) + level_db


def floor_half(v: float) -> float:
    """Round down to the sliders' 0.5 dB steps."""
    r = math.floor(v * 2 + 1e-6) / 2
    return 0.0 if r == 0 else r


def compensating_level(gains: dict[int, float], band_db: dict[int, float] | None = None) -> float:
    """EQ level that cancels the average boost. Cuts are not made up for: that would only add level."""
    net = max(net_eq_db(gains), net_eq_db(gains, band_db=band_db))
    return max(MIN_LEVEL_DB, floor_half(min(0.0, -net)))


@dataclass
class LevelCheck:
    peak_dbfs: float
    clipped: bool
    warnings: list[str] = field(default_factory=list)


def _has_flat_tops(x: np.ndarray, peak: float) -> bool:
    """Several runs of identical samples at the peak: clipped before the file was saved at a lower level."""
    for s in (1.0, -1.0):
        top = (s * x >= peak * 0.9999).astype(np.int8)
        edges = np.flatnonzero(np.diff(np.r_[0, top, 0]))
        if np.count_nonzero(edges[1::2] - edges[::2] >= 4) >= 3:
            return True
    return False


def measure_level(samples: np.ndarray, extra_peak: float = 0.0) -> LevelCheck:
    """``samples``: (n,) or (channels, n). Channels are checked separately, as averaging them hides clipping.

    ``extra_peak`` is a higher linear peak seen while recording, if any."""
    x = np.atleast_2d(np.asarray(samples, dtype=np.float64))
    peaks = [float(np.max(np.abs(ch))) if ch.size else 0.0 for ch in x]
    peak = max([extra_peak, *peaks])
    db = 20 * math.log10(max(peak, 1e-9))
    clipped = db >= CLIP_PEAK_DBFS or any(p > 0.05 and _has_flat_tops(ch, p) for ch, p in zip(x, peaks))
    out = LevelCheck(db, clipped)
    if clipped:
        out.warnings.append(f"The recording is clipped (distorted): {INPUT_ADVICE}, then record again.")
    elif db > HOT_PEAK_DBFS:
        out.warnings.append(f"Too hot: peaks are above {HOT_PEAK_DBFS:g} dBFS and may clip. To fix it, "
                            f"{INPUT_ADVICE}, then record again. Aim for -12 to -6 dBFS.")
    return out
