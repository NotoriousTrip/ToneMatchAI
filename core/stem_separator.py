"""Isolate the bass from a song, with a clearly labelled fallback.

What it is
----------
:func:`separate_bass` returns the bass part of a song section.

* **Demucs** (``htdemucs``, MIT licence, ~80 MB model) when the optional
  separation add-on (torch CPU + demucs) is installed: in this Python when
  developing, in a private runtime (:mod:`core.separation_addon`) in the packaged app. The model is
  downloaded once, on request, into ``<data>\\models`` (``TORCH_HOME``), never
  into the user's profile cache.
* **Fallback** when it is not: the full mix, low-pass filtered so the bass
  range dominates. Instruments overlap the bass there, and nothing above
  ~1 kHz can be attributed to the bass, so the result is marked
  ``reliable=False`` and only bands up to 1 kHz are used for matching.

How it works
------------
Results are cached in ``<data>\\analysis`` under a key made from the file's
SHA-256, the section and the method, so re-analysing the same song is
instant. Progress is reported through a callback (0..1); the caller runs this
off the GUI thread.
"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from core import separation_addon, separation_worker
from core.app_paths import AppPaths
from core.audio_loader import AudioClip, load_audio

FALLBACK_CUTOFF_HZ = 1000.0
Progress = Callable[[float, str], None]


@dataclass
class BassStem:
    samples: np.ndarray   # mono float32
    sr: int
    method: str           # "demucs" | "lowpass_fallback"
    reliable: bool
    note: str
    max_reliable_hz: float
    cached: bool = False


def file_sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def models_dir(paths: AppPaths) -> Path:
    return paths.root / "models"


def _in_process() -> bool:
    """torch + demucs importable in this Python (development install, never the packaged app)."""
    return not getattr(sys, "frozen", False) and all(
        importlib.util.find_spec(m) is not None for m in ("torch", "demucs"))


def separation_installed(paths: AppPaths) -> bool:
    return _in_process() or separation_addon.is_installed(paths)


def model_downloaded(paths: AppPaths) -> bool:
    return separation_worker.find_model(models_dir(paths)) is not None


def separation_status(paths: AppPaths) -> tuple[bool, str]:
    if not separation_installed(paths):
        return False, ("Bass separation is not installed (optional). Without it songs are analysed with the "
                       "less reliable full-mix fallback; Title + Artist mode does not need it.")
    if not model_downloaded(paths):
        return False, "Bass separation is installed; its model (~80 MB) will be downloaded on first use."
    return True, "Bass separation ready (Demucs htdemucs, CPU)."


def setup_label(paths: AppPaths) -> str:
    """Text for the one button that gets separation working."""
    if separation_installed(paths):
        return "Download separation model (~80 MB)"
    return f"Download bass-separation add-on (~{separation_addon.download_size_mb() + 84} MB, about 1 GB on disk)"


def setup_separation(paths: AppPaths, progress: Progress | None = None) -> None:
    """Install whatever is missing: the add-on (if needed), then the model."""
    progress = progress or (lambda f, m: None)
    if not separation_installed(paths):
        separation_addon.install(paths, lambda f, m: progress(0.9 * f, m))
    if not model_downloaded(paths):
        progress(0.92, "Downloading the separation model (~80 MB)…")
        if _in_process():
            separation_worker.download(models_dir(paths))
        else:
            separation_addon.download_model(paths, models_dir(paths))
    progress(1.0, "Bass separation ready")


def _cache_path(paths: AppPaths, digest: str, start: float, end: float | None, method: str) -> Path:
    tag = f"{digest[:32]}_{start:.2f}_{'end' if end is None else f'{end:.2f}'}_{method}"
    return paths.analysis / f"bass_{tag}.npy"


def _lowpass(x: np.ndarray, sr: int, cutoff: float) -> np.ndarray:
    from scipy.signal import butter, sosfiltfilt

    sos = butter(4, cutoff, btype="low", fs=sr, output="sos")
    return sosfiltfilt(sos, x).astype(np.float32)


def _fallback(clip: AudioClip, reason: str) -> BassStem:
    mono = clip.samples.mean(axis=0) if clip.samples.ndim == 2 else clip.samples
    return BassStem(
        _lowpass(mono, clip.sr, FALLBACK_CUTOFF_HZ), clip.sr, "lowpass_fallback", False,
        f"Less reliable: {reason} The full mix was analysed with a low-pass focus, so other instruments "
        f"are included and bands above {FALLBACK_CUTOFF_HZ:g} Hz are not matched.",
        FALLBACK_CUTOFF_HZ,
    )


def _demucs(clip: AudioClip, paths: AppPaths, progress: Progress) -> np.ndarray:
    stereo = clip.samples if clip.samples.ndim == 2 else np.vstack([clip.samples, clip.samples])
    if _in_process():
        return separation_worker.separate(stereo, models_dir(paths), progress)
    return separation_addon.separate(paths, stereo, models_dir(paths), progress)


def separate_bass(
    path: str | Path,
    paths: AppPaths,
    start_s: float | None = None,
    end_s: float | None = None,
    *,
    progress: Progress | None = None,
    allow_download: bool = True,
) -> BassStem:
    progress = progress or (lambda f, m: None)
    p = Path(path)
    progress(0.0, "Reading song…")
    digest = file_sha256(p)
    start = float(start_s or 0.0)

    can_separate = separation_installed(paths) and (allow_download or model_downloaded(paths))
    method = "demucs" if can_separate else "lowpass_fallback"
    cache = _cache_path(paths, digest, start, end_s, method)
    if method == "demucs" and cache.is_file():
        progress(1.0, "Using cached bass stem")
        return BassStem(np.load(cache), 44100, "demucs", True, "Bass isolated with Demucs (cached).", 22050.0, True)

    clip = load_audio(p, start_s, end_s, mono=False)
    if method == "lowpass_fallback":
        reason = ("bass separation is not installed." if not separation_installed(paths)
                  else "the separation model has not been downloaded.")
        progress(1.0, "Fallback analysis")
        return _fallback(clip, reason)
    try:
        bass = _demucs(clip, paths, progress)
    except Exception as exc:  # noqa: BLE001 - e.g. download blocked, out of memory
        progress(1.0, "Fallback analysis")
        return _fallback(clip, f"bass separation failed ({type(exc).__name__}: {str(exc)[:120]}).")
    paths.analysis.mkdir(parents=True, exist_ok=True)
    np.save(cache, bass)
    progress(1.0, "Bass separated")
    return BassStem(bass, clip.sr, "demucs", True, "Bass isolated with Demucs (htdemucs).", 22050.0)
