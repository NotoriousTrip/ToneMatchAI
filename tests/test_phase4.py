"""Phase 4: gear database, providers, capture library, dynamics estimates, modes, dynamics mapping."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from pydantic import ValidationError

from core.capture_manager import CaptureError, CaptureLibrary, best_match, read_nam_metadata
from core.dynamics_estimator import MAX_COMP, MAX_DRIVE, estimate_dynamics, suggest_settings
from core.gear_research import (
    DEFAULT_DB, GearDB, GearFact, LocalDBProvider, WebResearchProvider, research_gear,
)
from core.tone_profile import CompressorSettings, DriveSettings, ToneProfile

SR = 44100


# ------------------------------------------------------------------ gear DB
def test_shipped_gear_db_is_valid_and_sourced():
    db = GearDB.load(DEFAULT_DB)
    assert 10 <= len(db.artists) <= 15
    for a in db.artists:
        for f in a.facts:
            if f.status in ("verified", "reported"):
                assert f.sources, (a.name, f.value)
    names = [a.name.lower() for a in db.artists]
    assert len(names) == len(set(names))


def test_fact_without_source_is_rejected():
    with pytest.raises(ValidationError):
        GearFact(category="amp", value="Some amp", status="verified", sources=[])
    with pytest.raises(ValidationError):
        GearFact(category="amp", value="Some amp", status="verified", sources=["http://insecure"])
    GearFact(category="amp", value="Guess", status="estimate")  # estimates may be unsourced


def test_db_rejects_unknown_fields(tmp_path):
    bad = {"schema_version": 1, "artists": [{"name": "X", "facts": [
        {"category": "amp", "value": "Y", "status": "estimate", "colour": "red"}]}]}
    p = tmp_path / "db.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(ValidationError):
        GearDB.load(p)


def test_local_lookup_is_case_and_accent_insensitive():
    prov = LocalDBProvider()
    assert prov.lookup("james JAMERSON", "")[0].name == "James Jamerson"
    assert prov.lookup("", "") is None
    assert prov.lookup("Nobody Atall", "") is None


def test_known_artist_report_is_sourced_and_never_claims_audio():
    r = research_gear("Cliff Burton", "Anesthesia")
    assert r.method == "local_db" and r.matched_artist == "Cliff Burton"
    assert r.sources and all(s.startswith("https://") for s in r.sources)
    assert r.hints.drive > 0  # fuzz tag
    text = "\n".join(r.lines())
    assert "no audio analysed" in text


def test_unknown_artist_falls_back_to_labelled_estimate():
    r = research_gear("Totally Unknown Band", "Song", "reggae")
    assert r.method == "style_estimate" and r.matched_artist is None and not r.facts
    assert any("Estimate: no verified gear information" in n for n in r.notes)
    assert "Estimate: no verified gear information" in r.lines()[0]
    assert r.hints.eq_tilt_db[65] > 0 and r.confidence.startswith("low")


def test_unknown_artist_without_genre_is_neutral():
    r = research_gear("Totally Unknown Band")
    assert all(v == 0 for v in r.hints.eq_tilt_db.values())


def test_web_provider_disabled_by_default(tmp_path):
    p = WebResearchProvider(tmp_path)
    assert not p.enabled and p.lookup("Flea", "") is None
    (tmp_path / "research.json").write_text(json.dumps({"web_research": {"enabled": True}}))
    p = WebResearchProvider(tmp_path)
    r = research_gear("Totally Unknown", "", "", providers=[p, LocalDBProvider()])
    assert r.method == "style_estimate"
    assert any("no backend" in n for n in r.notes)


def test_eq_tilt_stays_small():
    for a in GearDB.load().artists:
        r = research_gear(a.name)
        assert all(abs(v) <= 3.0 for v in r.hints.eq_tilt_db.values())


# ------------------------------------------------------------------ captures
def _nam(path: Path, **meta) -> Path:
    path.write_text(json.dumps({"version": "0.5.4", "architecture": "WaveNet", "config": {}, "weights": [0.0] * 4,
                                "sample_rate": 48000, "metadata": meta}))
    return path


def _ir(path: Path, seconds: float = 0.2) -> Path:
    sf.write(path, np.r_[1.0, np.zeros(int(SR * seconds) - 1)], SR)
    return path


def test_read_nam_metadata(tmp_path):
    m = read_nam_metadata(_nam(tmp_path / "a.nam", name="SVT", gear_make="Ampeg", gear_model="SVT",
                               gear_type="amp", tone_type="clean"))
    assert m["architecture"] == "WaveNet" and m["manufacturer"] == "Ampeg" and m["sample_rate"] == 48000


def test_read_nam_rejects_garbage(tmp_path):
    (tmp_path / "x.nam").write_text("not json")
    with pytest.raises(CaptureError):
        read_nam_metadata(tmp_path / "x.nam")
    (tmp_path / "y.nam").write_text(json.dumps({"hello": 1}))
    with pytest.raises(CaptureError):
        read_nam_metadata(tmp_path / "y.nam")


def test_real_example_capture_reads(tmp_path):
    real = Path(__file__).parent / "fixtures" / "real"
    for p in real.glob("*.nam"):
        assert read_nam_metadata(p)["architecture"]


def test_import_copies_and_guesses(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    lib = CaptureLibrary(tmp_path / "data")
    item = lib.import_file(_nam(src / "b15.nam", gear_make="Ampeg", gear_model="B-15"), instrument="bass")
    assert Path(item.path).parent == (tmp_path / "data" / "captures").resolve()
    assert (src / "b15.nam").exists() and item.amp_type == "vintage_tube" and item.instrument == "bass"
    again = lib.import_file(Path(item.path))  # already inside the library: no second copy
    assert again.id == item.id
    ir = lib.import_file(_ir(src / "cab.wav"))
    assert ir.kind == "ir" and ir.gear_type == "cab"
    assert len(lib.all()) == 2 and len(lib.all("nam")) == 1


def test_import_rejects_bad_files(tmp_path):
    lib = CaptureLibrary(tmp_path / "data")
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(CaptureError):
        lib.import_file(tmp_path / "x.txt")
    with pytest.raises(CaptureError):
        lib.import_file(_ir(tmp_path / "long.wav", 3.0))
    with pytest.raises(CaptureError):
        lib.import_file(_nam(tmp_path / "c.nam"), amp_type="spaceship")


def test_update_and_remove(tmp_path):
    lib = CaptureLibrary(tmp_path / "data")
    item = lib.import_file(_nam(tmp_path / "c.nam"))
    item = lib.update(item.id, amp_type="modern_solid_state", instrument="bass", license="MIT")
    assert item.license == "MIT"
    with pytest.raises(CaptureError):
        lib.update(item.id, path="C:/evil")
    lib.remove(item.id)
    assert lib.all() == []
    assert Path(item.path).exists()  # removing from the library keeps the file


def test_best_match_scoring(tmp_path):
    lib = CaptureLibrary(tmp_path / "data")
    tube = lib.import_file(_nam(tmp_path / "t.nam", name="Tube"), amp_type="vintage_tube", instrument="bass")
    ss = lib.import_file(_nam(tmp_path / "s.nam", name="SS"), amp_type="modern_solid_state", instrument="bass")
    lib.import_file(_nam(tmp_path / "g.nam", name="Guitar"), amp_type="vintage_tube", instrument="guitar")
    m = lib.best_match("vintage_tube")
    assert m.good and m.item.id == tube.id
    m = lib.best_match("modern_solid_state")
    assert m.good and m.item.id == ss.id
    m = lib.best_match("vintage_solid_state")  # only a related type exists
    assert m.item.id == ss.id and not m.good and "Recommend obtaining" in m.recommendation


def test_best_match_empty_or_missing(tmp_path):
    m = best_match([], "vintage_tube")
    assert m.item is None and "vintage tube" in m.recommendation
    lib = CaptureLibrary(tmp_path / "data")
    item = lib.import_file(_nam(tmp_path / "t.nam"), amp_type="vintage_tube", instrument="bass")
    Path(item.path).unlink()
    assert lib.best_match("vintage_tube").item is None


# ------------------------------------------------------------------ dynamics
def _plucked(f0=55.0, seconds=4.0, decay=6.0):
    t = np.arange(int(SR * seconds)) / SR
    y = np.zeros_like(t)
    n = int(0.25 * SR)
    for s in range(0, len(t) - n, n):
        tt = t[:n]
        y[s:s + n] = np.exp(-tt * decay) * (np.sin(2 * np.pi * f0 * tt) + 0.3 * np.sin(4 * np.pi * f0 * tt))
    return 0.5 * y


def _compress(y, ratio=6.0, thr_db=-30.0):
    env = np.sqrt(np.convolve(y**2, np.ones(441) / 441, mode="same") + 1e-12)
    lvl = 20 * np.log10(env)
    gain_db = np.where(lvl > thr_db, (thr_db - lvl) * (1 - 1 / ratio), 0.0)
    return y * 10 ** (gain_db / 20)


def test_compressed_signal_has_lower_crest():
    clean = estimate_dynamics(_plucked(), SR)
    comp = estimate_dynamics(_compress(_plucked()), SR)
    assert comp.crest_db < clean.crest_db - 1.0
    assert comp.punch_db < clean.punch_db


def test_distorted_signal_has_more_upper_harmonics_and_odd():
    clean = estimate_dynamics(_plucked(), SR)
    dist = estimate_dynamics(np.tanh(8 * _plucked()) * 0.4, SR)
    assert dist.high_harmonic_db > clean.high_harmonic_db + 6
    assert dist.odd_even_db > clean.odd_even_db


def test_suggestions_are_capped_and_keep_headroom():
    dist = estimate_dynamics(np.sign(_plucked()) * 0.3, SR)  # square wave: extreme
    clean = estimate_dynamics(_plucked(), SR)
    s = suggest_settings(dist, clean, allow_drive=True)
    assert s.compression_amount <= MAX_COMP and s.drive_amount <= MAX_DRIVE
    assert s.compressor.level_db == 0 and s.drive.level_db == 0
    assert s.drive.enabled


def test_clean_reference_vs_itself_turns_everything_off():
    e = estimate_dynamics(_plucked(), SR)
    s = suggest_settings(e, e)
    assert not s.compressor.enabled and not s.drive.enabled
    assert s.method == "relative to your dry sample"


def test_silence_does_not_crash():
    e = estimate_dynamics(np.zeros(SR), SR)
    assert e.high_harmonic_db is None
    with pytest.raises(ValueError):
        estimate_dynamics(np.zeros(100), SR)


# ------------------------------------------------------------------ profile + mapping
def test_dynamics_settings_validate_ranges():
    with pytest.raises(ValidationError):
        CompressorSettings(amount=1.5)
    with pytest.raises(ValidationError):
        CompressorSettings(attack_ms=0.0)
    with pytest.raises(ValidationError):
        DriveSettings(level_db=13)
    CompressorSettings(attack_ms=0.1, release_ms=1000, level_db=-18)


def _template():
    from integrations.openstudio_preset import load_preset
    p = Path(__file__).parent / "fixtures" / "real" / "bass_template.ospreset"
    if not p.exists():
        pytest.skip("real template fixture missing")
    return load_preset(p)


def test_unverified_dynamics_are_not_written_by_default():
    from integrations.tone_translation import VERIFIED_DYNAMICS_PARAMS, generate_from_template
    tpl = _template()
    prof = ToneProfile(compressor=CompressorSettings(enabled=True, amount=0.5), drive=DriveSettings(enabled=True))
    g = generate_from_template(prof, tpl, "x")
    names = {u.name for u in g.unmapped}
    unverified = {"compressorEnabled", "compressorComp", "precisionDriveDrive"} - VERIFIED_DYNAMICS_PARAMS
    assert unverified <= names
    for pid in unverified:
        assert g.tree.get(pid) == tpl.tree.get(pid)


def test_dynamics_written_when_allowed_and_nothing_else_changes():
    from integrations.tone_translation import DYNAMICS_PARAM_RANGES, generate_from_template
    tpl = _template()
    prof = ToneProfile(compressor=CompressorSettings(enabled=True, amount=0.5, attack_ms=12, mix=0.6),
                       drive=DriveSettings(enabled=True, drive=0.2, level_db=0))
    g = generate_from_template(prof, tpl, "x", allow_unverified_dynamics=True)
    assert g.tree.get("compressorEnabled") == 1.0 and g.tree.get("compressorComp") == 0.5
    assert g.tree.get("precisionDriveVolumeDb") == 0.0 and g.tree.get("precisionDriveDrive") == 0.2
    for pid, v in g.requested.items():
        if pid in DYNAMICS_PARAM_RANGES:
            lo, hi = DYNAMICS_PARAM_RANGES[pid]
            assert lo <= v <= hi
    from integrations.tone_translation import VERIFIED_DYNAMICS_PARAMS
    assert any("UNVERIFIED" in n for n in g.notes) == (not set(DYNAMICS_PARAM_RANGES) <= VERIFIED_DYNAMICS_PARAMS)
    # Verified mappings are written without the override.
    g2 = generate_from_template(prof, tpl, "x")
    for pid in VERIFIED_DYNAMICS_PARAMS:
        assert g2.tree.get(pid) == g.tree.get(pid)
    assert {c.id for c in g.changes} <= set(DYNAMICS_PARAM_RANGES) | set(g.requested)


def test_dynamics_mapping_rejects_out_of_range():
    from integrations.tone_translation import PresetFormatError, dynamics_param_values
    prof = ToneProfile(compressor=CompressorSettings())
    object.__setattr__(prof.compressor, "attack_ms", 80.0)  # bypass validation to test the guard
    with pytest.raises(PresetFormatError):
        dynamics_param_values(prof)


# ------------------------------------------------------------------ modes
def test_title_mode_profile_and_capture(tmp_path):
    from core.tone_modes import suggest_title
    lib = CaptureLibrary(tmp_path / "data")
    s = suggest_title("James Jamerson", library=lib)
    assert s.mode == "title" and "no audio analysed" in s.analysis_method
    assert any("Precision" in v for v in s.verified)
    assert s.capture.recommendation and "vintage tube" in s.capture.recommendation
    assert s.profile.graphic_eq[8000] < 0
    lib.import_file(_nam(tmp_path / "t.nam"), amp_type="vintage_tube", instrument="bass")
    assert suggest_title("James Jamerson", library=lib).capture.good


def test_title_mode_unknown_artist_is_labelled(tmp_path):
    from core.tone_modes import suggest_title
    s = suggest_title("Nobody Known", genre="metal")
    assert not s.verified and s.confidence.startswith("low")
    assert any("Estimate: no verified gear information" in e for e in s.estimates)
    assert "\n".join(s.lines()).count("Verified: nothing") == 1
