"""Song + user's dry bass -> suggested Graphic EQ (one call, run off the GUI thread).

The dry bass sample comes from the active equipment profile
(:mod:`core.equipment_profiles`, chosen on the *My Equipment* page). Without one, the synthetic stand-in
from :mod:`core.standin_di` is used and every result says it is a guess.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.app_paths import AppPaths, atomic_write_bytes
from core.audio_analyzer import ToneAnalysis, analyze
from core.audio_loader import load_audio
from core.dynamics_estimator import DynamicsEstimate, DynamicsSuggestion, estimate_dynamics, suggest_settings
from core.standin_di import STANDIN_LABEL, standin_di
from core.stem_separator import BassStem, separate_bass
from core.tone_matcher import DEFAULT_INTENSITY, DEFAULT_LIMIT_DB, MatchResult, match_tone

Progress = Callable[[float, str], None]


def get_user_sample(paths: AppPaths) -> Path | None:
    """Dry bass sample of the active equipment profile."""
    from core.equipment_profiles import EquipmentProfiles

    return EquipmentProfiles(paths).sample()


def set_user_sample(paths: AppPaths, path: Path | None) -> None:
    from core.equipment_profiles import EquipmentProfiles

    EquipmentProfiles(paths).set_sample(path)

@dataclass
class AnalysisOutcome:
    song: ToneAnalysis
    user: ToneAnalysis
    stem: BassStem
    match: MatchResult
    user_sample_label: str
    warnings: list[str] = field(default_factory=list)
    song_dynamics: DynamicsEstimate | None = None
    user_dynamics: DynamicsEstimate | None = None   # None when the stand-in was used
    dynamics: DynamicsSuggestion | None = None

    def report_lines(self) -> list[str]:
        lines = [f"Bass source: {self.stem.note}", f"Your sample: {self.user_sample_label}", "Song bass:"]
        lines += [f"  {line}" for line in self.song.summary_lines()]
        lines.append("Your bass:")
        lines += [f"  {line}" for line in self.user.summary_lines()]
        lines += self.match.summary_lines()
        if self.song_dynamics is not None:
            lines.append("Song bass dynamics:")
            lines += [f"  {line}" for line in self.song_dynamics.lines()]
        if self.dynamics is not None:
            lines += self.dynamics.lines()
        lines += [f"⚠ {w}" for w in self.warnings]
        return lines


def run_analysis(
    song_path: str | Path,
    paths: AppPaths,
    *,
    start_s: float | None = None,
    end_s: float | None = None,
    user_sample: str | Path | None = None,
    intensity: float = DEFAULT_INTENSITY,
    limit_db: float = DEFAULT_LIMIT_DB,
    progress: Progress | None = None,
    allow_download: bool = True,
    allow_drive: bool = False,
) -> AnalysisOutcome:
    progress = progress or (lambda f, m: None)
    stem = separate_bass(song_path, paths, start_s, end_s,
                         progress=lambda f, m: progress(0.8 * f, m), allow_download=allow_download)
    progress(0.85, "Analysing song bass…")
    song = analyze(stem.samples, stem.sr)

    progress(0.9, "Analysing your bass sample…")
    if user_sample:
        clip = load_audio(user_sample)
        user = analyze(clip.samples, clip.sr)
        label, standin = Path(user_sample).name, False
    else:
        user = analyze(standin_di(), 44100)
        label, standin = STANDIN_LABEL, True

    match = match_tone(song, user, intensity=intensity, limit_db=limit_db,
                       max_reliable_hz=stem.max_reliable_hz, reliable_source=stem.reliable, user_is_standin=standin)
    progress(0.95, "Estimating compression and drive…")
    warnings = song.warnings + [f"(your sample) {w}" for w in user.warnings]
    song_dyn = user_dyn = suggestion = None
    try:
        song_dyn = estimate_dynamics(stem.samples, stem.sr)
        if not standin:
            user_dyn = estimate_dynamics(clip.samples, clip.sr)
        suggestion = suggest_settings(song_dyn, user_dyn, reliable=stem.reliable, allow_drive=allow_drive)
    except ValueError as exc:
        warnings.append(f"Compression/drive not estimated: {exc}")
    progress(1.0, "Done")
    return AnalysisOutcome(song, user, stem, match, label, warnings, song_dyn, user_dyn, suggestion)
