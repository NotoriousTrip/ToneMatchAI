"""Estimate compression and drive from audio, and turn them into safe settings.

Everything here is an *estimate*. A separated bass stem carries the whole
recording chain (player, bass, amp, desk, mastering), so a low crest factor or
strong harmonics say "compressed / driven somewhere", not which pedal did it.

Measurements (on active, playing frames only)
---------------------------------------------
* **Crest factor** - 99.9th-percentile peak over RMS of the playing part. Uncompressed bass
  DI is typically ~14-18 dB; heavily compressed bass ~8-10 dB.
* **Transient punch** - how far a 5 ms envelope falls from each note's peak
  to 120 ms later (dB). Small = sustained/compressed, large = percussive.
* **Harmonics** - per frame, the strongest peak in 35-350 Hz is taken as the
  fundamental; harmonics 2-10 are measured. The
  energy in harmonics 5-10 relative to harmonics 1-4, in dB (``high_harmonic_db``). ``odd_even_db`` is odd
  (3,5,7,9) minus even (2,4,6,8,10) harmonic energy: symmetric clipping
  (fuzz, solid-state) is odd-heavy, asymmetric (tube-like) adds even ones.

When the user's real dry sample (not the synthetic stand-in) is supplied as ``reference`` the settings come from
the *difference* between song and user, which is much more meaningful than
absolute numbers. Without one, conservative absolute thresholds are used.

Both pedals are OFF unless the evidence is clear, because both push the amp
capture harder and can be heard as static while playing:

* Compressor: needs a separated stem, the user's own sample and a crest factor
  at least 4 dB lower than it. Gentle: amount <= 0.35, mix <= 0.5, level 0 dB.
* Drive: needs the same plus clearly stronger upper harmonics over enough
  frames, *and* the user's permission (``allow_drive``). Capped at 0.25.

Gear and genre hints never switch either one on.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from core.tone_profile import CompressorSettings, DriveSettings

EPS = 1e-12
MAX_COMP = 0.35
MAX_DRIVE = 0.25
COMP_MIX = 0.4
CLEAR_CREST_DB = 4.0          # crest factor drop that counts as clear compression
CLEAR_HARMONICS_DB = 12.0     # upper-harmonic rise over the user's own bass that counts as saturation
CLEAR_HARMONICS_ABS_DB = -12.0
MIN_HARMONIC_FRAMES = 20


@dataclass
class DynamicsEstimate:
    crest_db: float
    punch_db: float | None
    high_harmonic_db: float | None
    odd_even_db: float | None
    harmonic_frames: int
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        def f(v, fmt):  # noqa: ANN001
            return "n/a" if v is None else format(v, fmt)
        return [
            f"Crest factor {self.crest_db:.1f} dB, transient punch {f(self.punch_db, '.1f')} dB (estimates)",
            f"Upper harmonics (5-10 vs 1-4) {f(self.high_harmonic_db, '+.1f')} dB, odd-even balance "
            f"{f(self.odd_even_db, '+.1f')} dB over {self.harmonic_frames} frames (estimates)",
        ] + [f"Note: {n}" for n in self.notes]


@dataclass
class DynamicsSuggestion:
    compressor: CompressorSettings
    drive: DriveSettings
    compression_amount: float
    drive_amount: float
    method: str                    # "relative to your dry sample" | "absolute thresholds"
    reasons: list[str] = field(default_factory=list)
    saturation_detected: bool = False  # high confidence, whether or not drive was allowed

    def lines(self) -> list[str]:
        c, d = self.compressor, self.drive
        return [
            f"Compressor (estimate, {self.method}): {'on' if c.enabled else 'off'}, amount {c.amount:.2f}, "
            f"attack {c.attack_ms:.0f} ms, release {c.release_ms:.0f} ms, mix {c.mix:.2f}, level {c.level_db:+.1f} dB",
            f"Drive (estimate, {self.method}): {'on' if d.enabled else 'off'}, drive {d.drive:.2f}, "
            f"bright {d.bright:.2f}, level {d.level_db:+.1f} dB",
        ] + [f"  {r}" for r in self.reasons]


def _active_mask(env_db: np.ndarray) -> np.ndarray:
    loud = np.percentile(env_db, 95)
    return env_db > max(-55.0, loud - 35.0)


def _frames(x: np.ndarray, size: int, hop: int) -> np.ndarray:
    n = 1 + max(0, (len(x) - size) // hop)
    idx = np.arange(size)[None, :] + hop * np.arange(n)[:, None]
    return x[np.minimum(idx, len(x) - 1)]


def estimate_dynamics(samples: np.ndarray, sr: int) -> DynamicsEstimate:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1:
        x = x.mean(axis=0)
    if len(x) < sr // 2:
        raise ValueError("Need at least 0.5 s of audio to estimate dynamics.")
    notes: list[str] = []

    # Crest factor over ~46 ms windows.
    win = max(256, int(0.046 * sr))
    fr = _frames(x, win, win)
    rms = np.sqrt(np.mean(fr**2, axis=1) + EPS)
    act = _active_mask(20 * np.log10(rms))
    if act.any():  # crest of the playing part as a whole (99.9th-percentile peak, robust to one click)
        xa = fr[act].ravel()
        crest = float(20 * np.log10((np.percentile(np.abs(xa), 99.9) + EPS) / (np.sqrt(np.mean(xa**2)) + EPS)))
    else:
        crest = 0.0

    # Transient punch from a 5 ms envelope.
    hop = max(1, int(0.005 * sr))
    env = 20 * np.log10(np.sqrt(np.mean(_frames(x, hop, hop) ** 2, axis=1) + EPS))
    eact = _active_mask(env)
    later = int(round(0.120 / 0.005))
    onsets = np.flatnonzero((np.diff(env) > 6.0) & eact[1:]) + 1
    drops, last = [], -later
    for i in onsets:
        if i - last < later or i + later + 8 >= len(env):
            continue
        last = i
        p = i + int(np.argmax(env[i:i + 8]))
        drops.append(env[p] - env[min(p + later, len(env) - 1)])
    punch = float(np.median(drops)) if len(drops) >= 3 else None
    if punch is None:
        notes.append("Too few clear note onsets to measure transients.")

    # Harmonic structure.
    n_fft = 8192
    freqs = np.fft.rfftfreq(n_fft, 1 / sr)
    window = np.hanning(n_fft)
    hframes = _frames(x, n_fft, n_fft // 2)
    hrms = np.sqrt(np.mean(hframes**2, axis=1) + EPS)
    hact = _active_mask(20 * np.log10(hrms))
    shares, balances = [], []
    lo_bin, hi_bin = np.searchsorted(freqs, 35), np.searchsorted(freqs, 350)
    for frame in hframes[hact][:400]:
        mag = np.abs(np.fft.rfft(frame * window)) ** 2
        f0 = freqs[lo_bin + int(np.argmax(mag[lo_bin:hi_bin]))]
        h = []
        for k in range(1, 11):
            fk = k * f0
            if fk >= sr / 2 - 50:
                break
            b0, b1 = np.searchsorted(freqs, fk * 0.97), np.searchsorted(freqs, fk * 1.03) + 1
            h.append(float(mag[b0:b1].max()) if b1 > b0 else 0.0)
        if len(h) < 10:
            continue
        h = np.array(h)
        total = float(mag[lo_bin:].sum()) + EPS
        if h.sum() / total < 0.3:  # not clearly harmonic (noise, chords, silence)
            continue
        shares.append(10 * np.log10((h[4:].sum() + EPS) / (h[:4].sum() + EPS)))
        odd, even = h[[2, 4, 6, 8]].sum(), h[[1, 3, 5, 7, 9]].sum()
        balances.append(10 * np.log10((odd + EPS) / (even + EPS)))
    if not shares:
        notes.append("No clearly pitched frames found; harmonic content not measured.")
    return DynamicsEstimate(
        crest_db=round(crest, 2),
        punch_db=None if punch is None else round(punch, 2),
        high_harmonic_db=round(float(np.median(shares)), 2) if shares else None,
        odd_even_db=round(float(np.median(balances)), 2) if balances else None,
        harmonic_frames=len(shares),
        notes=notes,
    )


def _clip(v: float, hi: float) -> float:
    return round(float(min(hi, max(0.0, v))), 2)


def suggest_settings(
    target: DynamicsEstimate,
    reference: DynamicsEstimate | None = None,
    *,
    reliable: bool = True,
    allow_drive: bool = False,
) -> DynamicsSuggestion:
    """Turn measurements into rack settings. ``reliable``: the bass was separated from the mix."""
    reasons: list[str] = []
    clear_comp = saturated = False
    if reference is not None:
        method = "relative to your dry sample"
        d_crest = reference.crest_db - target.crest_db
        comp = d_crest / 20.0
        clear_comp = reliable and d_crest >= CLEAR_CREST_DB
        reasons.append(f"Song crest factor is {d_crest:+.1f} dB lower than your sample.")
        if target.high_harmonic_db is not None and reference.high_harmonic_db is not None:
            d_h = target.high_harmonic_db - reference.high_harmonic_db
            drive = (d_h - 6.0) / 48.0
            saturated = (reliable and d_h >= CLEAR_HARMONICS_DB and target.high_harmonic_db >= CLEAR_HARMONICS_ABS_DB
                         and min(target.harmonic_frames, reference.harmonic_frames) >= MIN_HARMONIC_FRAMES)
            reasons.append(f"Song upper harmonics are {d_h:+.1f} dB vs your sample.")
        else:
            drive = 0.0
    else:
        method = "absolute thresholds"
        comp = (14.0 - target.crest_db) / 20.0
        reasons.append(f"Crest factor {target.crest_db:.1f} dB (uncompressed bass is roughly 14-18 dB).")
        hh = target.high_harmonic_db if target.high_harmonic_db is not None else -60.0
        drive = (hh + 18.0) / 60.0
        reasons.append(f"Upper harmonics {hh:+.1f} dB re the lower ones (clean bass is usually below about -18 dB).")
    if target.punch_db is not None and target.punch_db < 6.0:
        comp += 0.05
        reasons.append(f"Notes sustain evenly (punch {target.punch_db:.1f} dB): a bit more compression.")
    comp, drive = _clip(comp, MAX_COMP), _clip(drive, MAX_DRIVE)

    percussive = target.punch_db is not None and target.punch_db >= 9.0
    compressor = CompressorSettings(
        enabled=clear_comp,
        amount=max(comp, 0.15) if clear_comp else 0.25,
        attack_ms=25.0 if percussive else 12.0,
        release_ms=150.0,
        mix=COMP_MIX,
        level_db=0.0,
    )
    odd_heavy = target.odd_even_db is not None and target.odd_even_db > 3.0
    drive_s = DriveSettings(
        enabled=saturated and allow_drive,
        drive=max(drive, 0.1) if saturated else 0.15,
        bright=0.5 if odd_heavy else 0.45,
        level_db=0.0,
    )
    if not compressor.enabled:
        reasons.append("Compressor left off: no clear evidence of compression (needs separated bass and your own dry sample).")
    if saturated and not allow_drive:
        reasons.append("The song's bass is clearly saturated, but drive was left off. Switch on 'Allow drive' and analyse "
                       "again to use it. It can add static.")
    elif not drive_s.enabled:
        reasons.append("Drive left off: no clear sign of distortion.")
    reasons.append("Output levels kept at 0 dB so the tone does not jump in volume.")
    return DynamicsSuggestion(compressor, drive_s, comp, drive, method, reasons, saturated)
