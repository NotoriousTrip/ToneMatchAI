"""A synthetic stand-in for a dry (DI) bass recording.

What it is
----------
A deterministic, generated bass-like signal: plucked notes on the open
E/A/D/G strings and a few fretted notes, with a fundamental, decaying
harmonics and a short pick/finger transient. It is **not** a real instrument.

It is used only when the person has not recorded or imported their own dry
bass yet. Everything matched against it is an *absolute guess*, and the app
says so. The real user must replace it with their own DI recording on the
"My Equipment" page.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

STANDIN_LABEL = "Synthetic stand-in DI (not a real bass; replace with your own dry recording)"
NOTES_HZ = (41.20, 55.00, 73.42, 98.00, 61.74, 82.41, 110.0, 130.81, 146.83, 49.0)


def standin_di(sr: int = 44100, seconds: float = 24.0, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros(int(sr * seconds), dtype=np.float64)
    note_len = int(sr * 1.2)
    t = np.arange(note_len) / sr
    pos = 0
    i = 0
    while pos + note_len <= len(out):
        f0 = NOTES_HZ[i % len(NOTES_HZ)]
        note = np.zeros(note_len)
        for h in range(1, 40):
            fh = f0 * h
            if fh > sr / 2 - 1000:
                break
            amp = (1.0 / h**1.1) * (1.0 if h < 3 else 0.8)
            decay = 1.5 + 0.9 * h  # higher harmonics die faster
            note += amp * np.exp(-decay * t) * np.sin(2 * np.pi * fh * t + rng.uniform(0, 2 * np.pi))
        click = rng.normal(0, 1, 300) * np.exp(-np.arange(300) / 40)
        note[:300] += 0.15 * click
        env = np.minimum(1.0, t / 0.004)  # 4 ms attack
        out[pos:pos + note_len] += note * env
        pos += int(sr * 1.4)  # small gap between notes
        i += 1
    out *= 0.3 / (np.max(np.abs(out)) + 1e-12)
    return out.astype(np.float32)


def write_standin_wav(path: Path, sr: int = 44100) -> Path:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), standin_di(sr), sr, subtype="PCM_24")
    return path
