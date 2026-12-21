"""Suggest a Graphic EQ that moves the user's bass toward a song's bass.

What it is
----------
:func:`match_tone` compares two :class:`~core.audio_analyzer.ToneAnalysis`
results (the song's bass and the user's dry bass) and returns a
:class:`~core.tone_profile.ToneProfile` plus an explanation.

How it works (conservative by design)
-------------------------------------
1. ``diff[band] = song_band_db - user_band_db`` (both are relative to their
   own total energy, so playing volume does not matter).
2. Bands that cannot be trusted get 0 dB: above the separation's reliable
   range (full-mix fallback) or with almost no energy in either signal.
3. The overall offset is removed (median of trusted bands), so the EQ shapes
   the tone instead of making it louder.
4. Scaled by the intensity (default 75 %).
5. Smoothed across neighbouring bands (0.25 / 0.5 / 0.25).
6. Boosts are softened (x0.75) - cuts are preferred.
7. Cuts are clamped to -6 dB by default (never beyond -12, OpenStudio's range),
   boosts to +4 dB, with no boosts at 4 kHz and above; rounded to 0.5 dB.
8. ``level_db`` (the mapped ``eqLevelDb``) cancels the predicted loudness gain.
   It is never above 0 dB, so the EQ does not make the tone louder.

HPF/LPF are not guessed; they stay Off. The output gain is left at 0.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core.audio_analyzer import ToneAnalysis
from core.tone_profile import GRAPHIC_EQ_BANDS_HZ, ToneProfile
from core.tone_safety import compensating_level, safe_gains

DEFAULT_INTENSITY = 0.75
DEFAULT_LIMIT_DB = 6.0
HARD_LIMIT_DB = 12.0
BOOST_FACTOR = 0.75
MIN_BAND_DB = -55.0  # bands quieter than this (re total) in both signals are ignored


@dataclass
class MatchResult:
    profile: ToneProfile
    raw_diff_db: dict[int, float]
    trusted: dict[int, bool]
    absolute_guess: bool
    reliable_source: bool
    confidence: str
    notes: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [f"Confidence: {self.confidence}"]
        lines.append("Suggested EQ: " + ", ".join(
            f"{hz if hz < 1000 else f'{hz // 1000}k'} {g:+.1f}" for hz, g in self.profile.graphic_eq.items()
        ) + f"; level {self.profile.level_db:+.1f} dB")
        lines += [f"Note: {n}" for n in self.notes]
        return lines


def _round_half(v: float) -> float:
    r = round(v * 2) / 2
    return 0.0 if r == 0 else r


def match_tone(
    song: ToneAnalysis,
    user: ToneAnalysis,
    *,
    intensity: float = DEFAULT_INTENSITY,
    limit_db: float = DEFAULT_LIMIT_DB,
    max_reliable_hz: float = 22050.0,
    reliable_source: bool = True,
    user_is_standin: bool = False,
) -> MatchResult:
    if not 0.0 <= intensity <= 1.0:
        raise ValueError("Intensity must be between 0 and 100 %")
    limit = min(abs(limit_db), HARD_LIMIT_DB)
    bands = list(GRAPHIC_EQ_BANDS_HZ)
    notes: list[str] = []

    raw = {hz: song.band_db[hz] - user.band_db[hz] for hz in bands}
    trusted = {
        hz: hz <= max_reliable_hz and max(song.band_db[hz], user.band_db[hz]) > MIN_BAND_DB for hz in bands
    }
    skipped = [hz for hz in bands if not trusted[hz]]
    if skipped:
        notes.append("Not matched (no reliable data): " + ", ".join(f"{hz} Hz" for hz in skipped) + ".")

    t_vals = sorted(raw[hz] for hz in bands if trusted[hz])
    offset = t_vals[len(t_vals) // 2] if t_vals else 0.0
    shaped = [(raw[hz] - offset) * intensity if trusted[hz] else 0.0 for hz in bands]

    smoothed = []
    for i, v in enumerate(shaped):
        if not trusted[bands[i]]:
            smoothed.append(0.0)
            continue
        left = shaped[i - 1] if i > 0 and trusted[bands[i - 1]] else v
        right = shaped[i + 1] if i + 1 < len(bands) and trusted[bands[i + 1]] else v
        smoothed.append(0.25 * left + 0.5 * v + 0.25 * right)

    gains: dict[int, float] = {}
    for hz, v in zip(bands, smoothed):
        if v > 0:
            v *= BOOST_FACTOR
        gains[hz] = _round_half(max(-limit, min(limit, v)))
    if any(abs(v) >= limit for v in smoothed):
        notes.append(f"Some bands were limited to ±{limit:g} dB.")

    safe = safe_gains(gains)
    if safe != gains:
        notes.append("Boosts were held back to avoid noise: none at 4 kHz and above, at most +4 dB elsewhere.")
    gains = safe
    level = compensating_level(gains, user.band_db)

    if user_is_standin:
        notes.append("Compared against a synthetic stand-in, not your bass: this is an absolute guess. "
                     "Record your own dry bass on the My Equipment page for a real match.")
    if not reliable_source:
        notes.append("The song's bass was not separated (full-mix fallback); treat this suggestion as rough.")
    notes.append("HPF and LPF are left off; ToneMatch AI does not guess filter corners yet.")
    confidence = (
        "low (absolute guess)" if user_is_standin else
        "low (full-mix fallback)" if not reliable_source else
        "medium (separated stem vs. your DI; amp capture and cab not modelled)"
    )
    profile = ToneProfile(graphic_eq=gains, level_db=level, eq_enabled=True)
    return MatchResult(profile, {hz: round(v, 2) for hz, v in raw.items()}, trusted, user_is_standin,
                       reliable_source, confidence, notes)
