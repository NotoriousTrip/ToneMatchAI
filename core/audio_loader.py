"""Load song and bass-sample files for analysis.

What it is
----------
One entry point, :func:`load_audio`, that turns MP3, WAV, FLAC, M4A, OGG (and
AIFF/AAC) files into a float32 NumPy array at 44.1 kHz, mono by default, with
an optional section (start/end seconds).

How it works
------------
* WAV/FLAC/OGG/AIFF are read with ``soundfile`` (libsndfile ships inside the
  wheel). Only the requested section is read from disk.
* Anything soundfile cannot read (MP3, M4A/AAC, unusual WAVs) is decoded by
  FFmpeg. FFmpeg comes from the ``imageio-ffmpeg`` wheel, so the person using
  the app never installs it by hand; an FFmpeg on PATH is used only as a fallback.
* Resampling uses ``soxr`` (high quality).
* Errors are reported as :class:`AudioLoadError` with a sentence a user can act on.
  Audio content is never logged.

Song sections are chosen by start/end time (or the entire song); ToneMatch AI
does not guess "verse"/"chorus" labels.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

TARGET_SR = 44100
SUPPORTED_EXTENSIONS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".aif", ".aiff")
MAX_SECONDS = 20 * 60
MIN_SECONDS = 1.0
_SOUNDFILE_FIRST = {".wav", ".flac", ".ogg", ".aif", ".aiff"}


class AudioLoadError(ValueError):
    """The file could not be used; the message is meant for the user."""


@dataclass
class AudioClip:
    samples: np.ndarray        # float32, shape (n,) mono or (channels, n)
    sr: int
    source: Path
    start_s: float
    file_duration_s: float | None

    @property
    def duration_s(self) -> float:
        return self.samples.shape[-1] / self.sr

    @property
    def channels(self) -> int:
        return 1 if self.samples.ndim == 1 else self.samples.shape[0]


def ffmpeg_exe() -> str | None:
    """FFmpeg bundled by imageio-ffmpeg, else one on PATH."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - package missing or binary not found
        return shutil.which("ffmpeg")


def _check_section(start_s: float | None, end_s: float | None) -> tuple[float, float | None]:
    start = float(start_s or 0.0)
    if start < 0:
        raise AudioLoadError("The section start cannot be negative.")
    if end_s is not None:
        end = float(end_s)
        if end - start < MIN_SECONDS:
            raise AudioLoadError(f"The section must be at least {MIN_SECONDS:g} s long (end after start).")
        return start, end
    return start, None


def _read_soundfile(path: Path, start: float, end: float | None) -> tuple[np.ndarray, int, float]:
    import soundfile as sf

    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        total = f.frames / sr if f.frames > 0 else None
        if total is None:
            raise RuntimeError("unknown length")
        if start >= total:
            raise AudioLoadError(f"The section starts at {start:g} s but the file is only {total:.1f} s long.")
        f.seek(int(start * sr))
        frames = -1 if end is None else max(0, int((min(end, total) - start) * sr))
        data = f.read(frames=frames, dtype="float32", always_2d=True)
    return data.T, sr, total


def _probe_duration(exe: str, path: Path) -> float | None:
    proc = subprocess.run(  # noqa: S603
        [exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True, errors="replace",
        creationflags=_NO_WINDOW,
    )
    import re

    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _read_ffmpeg(path: Path, start: float, end: float | None, channels: int) -> tuple[np.ndarray, int, float | None]:
    exe = ffmpeg_exe()
    if not exe:
        raise AudioLoadError("This file needs FFmpeg to decode and FFmpeg is not available. Reinstall ToneMatch AI.")
    total = _probe_duration(exe, path)
    if total is not None and start >= total:
        raise AudioLoadError(f"The section starts at {start:g} s but the file is only {total:.1f} s long.")
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if end is not None:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += ["-vn", "-ac", str(channels), "-ar", str(TARGET_SR), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)  # noqa: S603
    if proc.returncode != 0 or not proc.stdout:
        reason = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no audio stream"]
        raise AudioLoadError(f"'{path.name}' could not be decoded (corrupt or not audio): {reason[0][:200]}")
    data = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)
    data = data[: len(data) - len(data) % channels].reshape(-1, channels).T
    return data, TARGET_SR, total


def _resample(data: np.ndarray, sr: int) -> np.ndarray:
    if sr == TARGET_SR:
        return data
    import soxr

    return np.ascontiguousarray(soxr.resample(data.T, sr, TARGET_SR, quality="HQ").T, dtype=np.float32)


def load_audio(
    path: str | Path,
    start_s: float | None = None,
    end_s: float | None = None,
    *,
    mono: bool = True,
) -> AudioClip:
    """Load ``path`` (section ``start_s``..``end_s``; ``None`` = to the end)."""
    p = Path(path)
    if not p.is_file():
        raise AudioLoadError(f"File not found: {p}")
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise AudioLoadError(
            f"'{p.suffix or p.name}' files are not supported. Use one of: {', '.join(SUPPORTED_EXTENSIONS)}."
        )
    if p.stat().st_size == 0:
        raise AudioLoadError(f"'{p.name}' is empty.")
    start, end = _check_section(start_s, end_s)
    if end is not None and end - start > MAX_SECONDS:
        raise AudioLoadError(f"Sections longer than {MAX_SECONDS // 60} minutes are not supported.")

    data = None
    total: float | None = None
    if ext in _SOUNDFILE_FIRST:
        try:
            data, sr, total = _read_soundfile(p, start, end)
        except AudioLoadError:
            raise
        except Exception:  # noqa: BLE001 - fall back to FFmpeg (e.g. compressed WAV)
            data = None
    if data is None:
        data, sr, total = _read_ffmpeg(p, start, end, 1 if mono else 2)

    if data.size == 0:
        raise AudioLoadError(f"'{p.name}' contains no audio in the chosen section.")
    if not np.all(np.isfinite(data)):
        raise AudioLoadError(f"'{p.name}' contains invalid samples (corrupt file?).")
    if mono:
        data = data.mean(axis=0) if data.ndim == 2 else data
    elif data.shape[0] == 1:
        data = np.vstack([data, data])
    elif data.shape[0] > 2:
        data = data[:2]
    data = _resample(np.asarray(data, dtype=np.float32), sr)
    if total is None and end is None and data.shape[-1] / TARGET_SR > MAX_SECONDS:
        raise AudioLoadError(f"Files longer than {MAX_SECONDS // 60} minutes are not supported; choose a section.")
    if data.shape[-1] / TARGET_SR < MIN_SECONDS:
        raise AudioLoadError(f"'{p.name}' is shorter than {MIN_SECONDS:g} s in the chosen section.")
    return AudioClip(data, TARGET_SR, p, start, total)
