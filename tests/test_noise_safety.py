"""0.1.1: no surprise drive/compression, no treble boosts, never louder than the template, clipping warnings."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from core.analysis_pipeline import AnalysisOutcome
from core.audio_analyzer import analyze
from core.dynamics_estimator import MAX_COMP, MAX_DRIVE, DynamicsEstimate, suggest_settings
from core.gear_research import GENRE_RULES, GearDB
from core.stem_separator import BassStem
from core.tone_matcher import match_tone
from core.tone_modes import suggest_audio, suggest_hybrid, suggest_title
from core.tone_profile import GRAPHIC_EQ_BANDS_HZ, CompressorSettings, DriveSettings, ToneProfile
from core.tone_safety import MAX_BOOST_DB, NO_BOOST_HZ, compensating_level, measure_level, net_eq_db, safe_gains
from integrations.noise_check import limit_to_template, noise_check, profile_net_db, template_net_db
from integrations.openstudio_preset import load_preset
from integrations.tone_translation import generate_from_template
from tests.fixtures.synthetic_presets import synthetic_library_bytes
from tests.test_audio_analysis import SR, tilted_noise

REAL = Path(__file__).parent / "fixtures" / "real" / "bass_template.ospreset"


def est(crest, hh, frames=60, punch=8.0):
    return DynamicsEstimate(crest, punch, hh, 0.0, frames)


CLEAN, SQUASHED = est(16, -30), est(8, -6)


def assert_safe(p: ToneProfile) -> None:
    for hz, g in p.graphic_eq.items():
        assert g <= (0 if hz in NO_BOOST_HZ else MAX_BOOST_DB), (hz, g)
    assert p.level_db <= 0 and profile_net_db(p) <= 1e-6


@pytest.fixture
def template(tmp_path):
    p = tmp_path / "Bass.ospreset"
    p.write_bytes(REAL.read_bytes() if REAL.is_file() else synthetic_library_bytes())
    return load_preset(p)


def outcome(dynamics, reliable=True) -> AnalysisOutcome:
    """Song much brighter than the user's bass, so the matcher wants treble boosts."""
    user = analyze(tilted_noise(), SR)
    song = analyze(tilted_noise(boost_hz=4000, boost_db=24), SR)
    stem = BassStem(np.zeros(SR, dtype=np.float32), SR, "demucs", reliable, 22050.0, "test")
    return AnalysisOutcome(song, user, stem, match_tone(song, user, intensity=1.0), "dry.wav",
                           song_dynamics=SQUASHED, user_dynamics=CLEAN, dynamics=dynamics)


# ------------------------------------------------------------------ title mode
def test_title_mode_never_switches_pedals_on():
    names = [a.name for a in GearDB.load().artists]
    for s in [suggest_title(n) for n in names] + [suggest_title("Nobody", genre=g) for g in GENRE_RULES]:
        assert not s.profile.drive.enabled and not s.profile.compressor.enabled
        assert_safe(s.profile)
    assert any("Suggestion only" in e and "drive" in e for e in suggest_title("Cliff Burton").estimates)


# ------------------------------------------------------------------ dynamics
def test_drive_needs_clear_saturation_and_permission():
    blocked = suggest_settings(SQUASHED, CLEAN)
    assert blocked.saturation_detected and not blocked.drive.enabled
    assert any("Allow drive" in r for r in blocked.reasons)
    on = suggest_settings(SQUASHED, CLEAN, allow_drive=True).drive
    assert on.enabled and on.drive <= MAX_DRIVE and on.level_db == 0
    for song, ref, reliable in [(SQUASHED, None, True), (SQUASHED, CLEAN, False), (est(8, -22), CLEAN, True),
                                (est(8, -6, frames=5), CLEAN, True)]:
        assert not suggest_settings(song, ref, reliable=reliable, allow_drive=True).drive.enabled


def test_compressor_needs_clear_evidence_and_is_gentle():
    c = suggest_settings(SQUASHED, CLEAN).compressor
    assert c.enabled and c.amount <= MAX_COMP and c.mix <= 0.5 and c.level_db == 0
    for song, ref, reliable in [(SQUASHED, None, True), (SQUASHED, CLEAN, False), (est(14, -30), CLEAN, True)]:
        assert not suggest_settings(song, ref, reliable=reliable).compressor.enabled


def test_audio_and_hybrid_stay_safe():
    o = outcome(suggest_settings(SQUASHED, CLEAN))
    for s in (suggest_audio(o), suggest_hybrid(o, "Cliff Burton")):
        assert not s.profile.drive.enabled
        assert_safe(s.profile)
    o = outcome(None)
    for s in (suggest_audio(o), suggest_hybrid(o, "Cliff Burton")):
        assert not s.profile.drive.enabled and not s.profile.compressor.enabled


# ------------------------------------------------------------------ EQ level
def test_gain_limits_and_compensation():
    g = safe_gains({hz: 9.0 for hz in GRAPHIC_EQ_BANDS_HZ} | {250: -8.0})
    assert g[125] == 4.0 and g[4000] == g[8000] == g[16000] == 0.0 and g[250] == -8.0
    assert compensating_level({hz: -6.0 for hz in GRAPHIC_EQ_BANDS_HZ}) == 0.0  # cuts are not made up for
    level = compensating_level(g)
    assert level < 0 and net_eq_db(g, level) <= 0


def test_never_louder_than_the_template(template):
    loud = ToneProfile(graphic_eq={125: 6.0, 250: 6.0}, level_db=3.0, compressor=CompressorSettings(level_db=5),
                       drive=DriveSettings(level_db=12))
    p, notes = limit_to_template(loud, template)
    assert loud.level_db == 3.0 and len(notes) == 3  # the input is not modified
    assert profile_net_db(p) <= template_net_db(template)
    assert p.compressor.level_db == template.tree.get("compressorVolumeDb")
    assert p.drive.level_db == template.tree.get("precisionDriveVolumeDb")
    tree = generate_from_template(p, template, "x").tree
    for pid in ("inputTrimDb", "outputTrimDb", "ampGainDb"):
        assert tree.get(pid) == template.tree.get(pid)
    assert tree.get("compressorVolumeDb") <= template.tree.get("compressorVolumeDb")


def test_quiet_template_eq_is_respected_and_quiet_tones_untouched(template):
    template.tree.set("eqEnabled", 1.0)
    template.tree.set("eqLevelDb", -6.0)
    p, _ = limit_to_template(ToneProfile(), template)
    assert p.level_db == -6.0
    quiet = ToneProfile(level_db=-9.0)
    assert limit_to_template(quiet, template) == (quiet, [])


# ------------------------------------------------------------------ noise check
def test_noise_check_clean_and_driven_template(template):
    template.tree.set("ampModelPath", "C:\\x\\Clean bass.nam")
    p = suggest_title("James Jamerson").profile
    nc = noise_check(p, template)
    assert nc.warnings == [] and nc.lines()[:2] == ["Drive: off", "Compressor: off"] and nc.net_eq_db <= 0
    for pid, v in (("precisionDriveEnabled", 1.0), ("chaosEnabled", 1.0), ("ampGainDb", 6.0)):
        template.tree.set(pid, v)
    template.tree.set("ampModelPath", "C:\\x\\SVT high gain.nam")
    text = "\n".join(noise_check(p, template).lines())
    for part in ("Precision Drive switched on (this tone switches it off)", "Distortion switched on. It stays on",
                 "Amp gain by +6.0 dB", "SVT high gain.nam"):
        assert part in text
    assert noise_check(ToneProfile(), template).drive_on  # pedals not written: the template's drive counts


# ------------------------------------------------------------------ input level
def _bass(peak, n=SR * 12):
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * 55 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t)) + 0.1 * np.sin(2 * np.pi * 110 * t)
    return (x / np.max(np.abs(x)) * peak).astype(np.float32)


def test_measure_level():
    assert measure_level(_bass(0.4)).warnings == []
    assert "Too hot" in measure_level(_bass(0.8)).warnings[0]
    clipped = np.clip(_bass(2.0), -1, 1)
    assert measure_level(clipped).clipped and measure_level(clipped * 0.4).clipped  # saved quieter after clipping
    assert measure_level(np.stack([clipped, np.zeros_like(clipped)])).clipped       # one hot channel
    assert measure_level(_bass(0.4), extra_peak=1.0).clipped


def test_equipment_page_warns(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ui.equipment_panel import EquipmentPanel

    for name, x, want in (("hot", _bass(0.8), "Too hot"), ("clip", np.clip(_bass(2.0), -1, 1), "clipped")):
        p = tmp_path / f"{name}.wav"
        sf.write(p, x, SR, subtype="PCM_24")
        text = EquipmentPanel._check(p)
        assert want in text and "turn down the JOYO USB/OTG volume or the rack Input" in text
    p = tmp_path / "ok.wav"
    sf.write(p, _bass(0.4), SR, subtype="PCM_24")
    assert "clipped" not in EquipmentPanel._check(p) and "Too hot" not in EquipmentPanel._check(p)


# ------------------------------------------------------------------ Apply dialog
def test_apply_shows_noise_check_and_cancel_stops(tmp_path, monkeypatch, template):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from core.app_paths import AppPaths
    from integrations.openstudio_bridge import OpenStudioBridge
    from ui import tone_generator_panel as tgp

    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / "data").ensure()
    panel = tgp.ToneGeneratorPanel(OpenStudioBridge(paths, library_dirs=[]), paths)
    panel.template_combo.addItem("t", str(template.source_path))
    panel.template_combo.setCurrentIndex(panel.template_combo.count() - 1)
    assert not panel.allow_drive.isChecked()
    panel.set_profile(ToneProfile(graphic_eq={125: 6.0}, level_db=2.0))
    seen = []
    monkeypatch.setattr(tgp.QMessageBox, "question", lambda *a, **k: seen.append(a[2]) or QMessageBox.Cancel)
    monkeypatch.setattr(panel.pool, "start", lambda w: pytest.fail("applied after Cancel"), raising=False)
    panel.apply()
    assert len(seen) == 1 and "Drive: off" in seen[0] and "Net EQ gain" in seen[0] and not panel._busy
    assert panel.level_slider.value() < 0  # lowered, and shown to the user
    app.processEvents()
