"""The three Tone Generator modes: Title+Artist, Audio, Hybrid.

* **Title + Artist** - no audio. Gear facts from :mod:`core.gear_research`
  (or a genre/style estimate) give an amp type (-> capture choice), a small
  baseline EQ tilt. Compressor and drive stay off; what the gear suggests is
  only shown as text. Everything tonal is an estimate; only the gear facts
  can be verified.
* **Audio** - the Phase 3 analysis (separated bass vs. the user's dry
  sample) gives the EQ, plus compression/drive estimates from the audio.
* **Hybrid** - audio decides EQ, compression and drive; gear info picks the
  capture and fills EQ bands the audio cannot be trusted on. Style hints
  never switch compression or drive on.

Drive is used only when the audio is clearly saturated and the user allows it
(see :mod:`core.dynamics_estimator`); :mod:`core.tone_safety` limits the EQ.

Each result carries ``analysis_method``, ``confidence``, ``sources`` and a
split between *verified* facts and *estimates*.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from core.analysis_pipeline import AnalysisOutcome
from core.capture_manager import CaptureLibrary, CaptureMatch
from core.gear_research import GearReport, ResearchProvider, research_gear
from core.tone_profile import GRAPHIC_EQ_BANDS_HZ, CompressorSettings, DriveSettings, ToneProfile
from core.tone_safety import compensating_level, safe_gains

Mode = Literal["title", "audio", "hybrid"]
MODE_LABELS = {"title": "Title + Artist", "audio": "Audio", "hybrid": "Hybrid"}


@dataclass
class ToneSuggestion:
    mode: Mode
    profile: ToneProfile
    analysis_method: str
    confidence: str
    verified: list[str] = field(default_factory=list)
    estimates: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    capture: CaptureMatch | None = None
    gear: GearReport | None = None
    audio: AnalysisOutcome | None = None
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"Mode: {MODE_LABELS[self.mode]}", f"Analysis method: {self.analysis_method}",
               f"Confidence: {self.confidence}"]
        out.append("Verified (with sources):" if self.verified else "Verified: nothing - every value below is an estimate.")
        out += [f"  ✔ {v}" for v in self.verified]
        out.append("Estimates:")
        out += [f"  ≈ {e}" for e in self.estimates]
        if self.capture is not None:
            if self.capture.item is not None:
                out.append(f"Amp capture: {self.capture.item.label()} (score {self.capture.score:g}: "
                           f"{'; '.join(self.capture.reasons)})")
            if self.capture.recommendation:
                out.append(f"Capture: {self.capture.recommendation}")
        out += [f"Note: {n}" for n in self.notes]
        out += [f"Source: {s}" for s in self.sources]
        return out


def _half(v: float) -> float:
    r = round(v * 2) / 2
    return 0.0 if r == 0 else r


def _pedals_off() -> tuple[CompressorSettings, DriveSettings]:
    """Both off, with gentle values in case the user switches them on."""
    return (CompressorSettings(enabled=False, amount=0.25, mix=0.4, level_db=0.0),
            DriveSettings(enabled=False, drive=0.15, bright=0.45, level_db=0.0))


def _hint_lines(compression: float, drive: float) -> list[str]:
    """What the gear/style points to, as text only."""
    out = []
    if compression >= 0.15:
        out.append("Suggestion only: this style often uses some compression. It is off; you can switch it on in the "
                   "signal chain.")
    if drive >= 0.15:
        out.append("Suggestion only: this gear or style often has some drive. It is off, because it can sound like "
                   "static; you can switch it on in the signal chain.")
    return out


def _gear_lines(gear: GearReport) -> tuple[list[str], list[str]]:
    verified, estimates = [], []
    for f in gear.facts:
        text = f"{f.category}: {f.value}"
        if f.status == "verified":
            verified.append(text)
        else:
            estimates.append(f"{text} ({f.status}; {f.notes or 'not confirmed by a second source'})")
    if not gear.facts:
        estimates.append("Estimate: no verified gear information - genre/style approximation.")
    estimates += [f"Tone rule: {r}" for r in gear.hints.reasons]
    return verified, estimates


def _dyn_lines(c: CompressorSettings, d: DriveSettings, basis: str) -> list[str]:
    return [
        f"Compressor {'on' if c.enabled else 'off'} (amount {c.amount:.2f}, attack {c.attack_ms:.0f} ms, "
        f"mix {c.mix:.2f}) - {basis}",
        f"Drive {'on' if d.enabled else 'off'} (drive {d.drive:.2f}, bright {d.bright:.2f}) - {basis}",
    ]


def suggest_title(
    artist: str, title: str = "", genre: str = "", *,
    library: CaptureLibrary | None = None,
    providers: list[ResearchProvider] | None = None,
) -> ToneSuggestion:
    gear = research_gear(artist, title, genre, providers)
    h = gear.hints
    gains = safe_gains({hz: _half(v) for hz, v in h.eq_tilt_db.items()})
    comp, drive = _pedals_off()
    profile = ToneProfile(graphic_eq=gains, level_db=compensating_level(gains), eq_enabled=True,
                          compressor=comp, drive=drive)
    verified, estimates = _gear_lines(gear)
    estimates.append("EQ: baseline tilt from gear/style rules of thumb (no audio analysed).")
    estimates += _dyn_lines(comp, drive, "off by default") + _hint_lines(h.compression, h.drive)
    capture = library.best_match(h.amp_type, want_drive=drive.enabled) if library else None
    method = "title+artist: " + ("local gear database" if gear.matched_artist else "genre/style estimate") + \
             " (no audio analysed)"
    return ToneSuggestion("title", profile, method, gear.confidence, verified, estimates, gear.sources,
                          capture, gear, None, gear.notes)


def suggest_audio(outcome: AnalysisOutcome, *, library: CaptureLibrary | None = None) -> ToneSuggestion:
    base = outcome.match.profile
    dyn = outcome.dynamics
    comp, drive = (dyn.compressor, dyn.drive) if dyn else _pedals_off()
    profile = base.model_copy(update={"compressor": comp, "drive": drive})
    estimates = ["EQ: " + "; ".join(outcome.match.summary_lines()[1:2])]
    if dyn:
        estimates += _dyn_lines(dyn.compressor, dyn.drive, f"from the audio ({dyn.method})")
    else:
        estimates.append("Compressor/drive: not estimated, so both are off.")
    capture = library.best_match(None, want_drive=drive.enabled) if library else None
    method = f"audio: {outcome.stem.method} bass vs {'stand-in' if outcome.user_dynamics is None else 'your dry sample'}"
    return ToneSuggestion("audio", profile, method, outcome.match.confidence, [], estimates, [],
                          capture, None, outcome, list(outcome.match.notes))


def suggest_hybrid(
    outcome: AnalysisOutcome, artist: str, title: str = "", genre: str = "", *,
    library: CaptureLibrary | None = None,
    providers: list[ResearchProvider] | None = None,
) -> ToneSuggestion:
    gear = research_gear(artist, title, genre, providers)
    h = gear.hints
    match = outcome.match
    gains = dict(match.profile.graphic_eq)
    filled = []
    for hz in GRAPHIC_EQ_BANDS_HZ:
        if not match.trusted[hz] and h.eq_tilt_db[hz]:
            gains[hz] = _half(h.eq_tilt_db[hz])
            filled.append(hz)
    notes = list(match.notes) + gear.notes
    if filled:
        notes.append("Bands without reliable audio data use the gear/style tilt: "
                     + ", ".join(f"{hz} Hz" for hz in filled) + ".")

    gains = safe_gains(gains)
    if outcome.dynamics is not None:
        dyn = outcome.dynamics
        comp, drive, basis = dyn.compressor, dyn.drive, f"from the audio ({dyn.method})"
    else:
        comp, drive = _pedals_off()
        basis = "off (audio dynamics unavailable)"

    profile = ToneProfile(graphic_eq=gains, level_db=compensating_level(gains, outcome.user.band_db), eq_enabled=True,
                          compressor=comp, drive=drive)
    verified, estimates = _gear_lines(gear)
    estimates.insert(0, "EQ: from the audio match" + (" + gear tilt in untrusted bands" if filled else ""))
    estimates += _dyn_lines(comp, drive, basis)
    estimates += _hint_lines(0.0 if comp.enabled else h.compression, 0.0 if drive.enabled else h.drive)
    capture = library.best_match(h.amp_type, want_drive=drive.enabled) if library else None
    conf = match.confidence if gear.matched_artist is None else f"{match.confidence}; gear: {gear.confidence}"
    method = (f"hybrid: audio ({outcome.stem.method}) for EQ/compression/drive + "
              f"{'local gear database' if gear.matched_artist else 'genre/style estimate'} for capture choice")
    return ToneSuggestion("hybrid", profile, method, conf, verified, estimates, gear.sources,
                          capture, gear, outcome, notes)
