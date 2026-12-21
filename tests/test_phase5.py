"""Phase 5: preset database, restore history, equipment profiles, settings, EQ preview."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from core.app_paths import AppPaths
from core.equipment_profiles import EquipmentProfiles, ProfileError
from core.eq_preview import apply_eq, render_preview
from core.preset_database import MIGRATIONS, SCHEMA_VERSION, PresetDatabase, is_own_preset_file
from core.restore_history import RestoreHistory
from core.settings import Settings
from core.tone_profile import ToneProfile

SR = 44100


@pytest.fixture
def paths(tmp_path) -> AppPaths:
    return AppPaths(tmp_path / "data").ensure()


def _profile(**eq) -> str:
    return ToneProfile(graphic_eq={int(k[1:]): v for k, v in eq.items()}).model_dump_json()


# ------------------------------------------------------------------ preset DB
def test_db_crud_and_profile_roundtrip(paths):
    db = PresetDatabase(paths.root)
    assert db.version() == SCHEMA_VERSION
    r = db.add(name="Funk", profile_json=_profile(b250=2.5), song="Funky Boxstep", artist="Kevin MacLeod",
               analysis_method="hybrid", mode="hybrid", sources=["https://x"], confidence="low", tags=["Funk", " slap "])
    assert r.tags == ["funk", "slap"] and r.sources == ["https://x"] and not r.favorite
    assert r.profile().graphic_eq[250] == 2.5
    r = db.update(r.id, rating=4, favorite=True, notes="nice", tags=["funk"])
    assert (r.rating, r.favorite, r.notes, r.tags) == (4, True, "nice", ["funk"])
    with pytest.raises(ValueError):
        db.update(r.id, rating=9)
    with pytest.raises(ValueError):
        db.update(r.id, id=5)
    r = db.mark_applied(r.id, "Funk - 001", "Preset Applied")
    assert r.openstudio_name == "Funk - 001" and r.last_applied_utc
    dup = db.duplicate(r.id)
    assert dup.id != r.id and dup.profile_json == r.profile_json and dup.file_path == "" and dup.tags == ["funk"]


def test_db_search(paths):
    db = PresetDatabase(paths.root)
    a = db.add(name="Motown thump", profile_json=_profile(), artist="James Jamerson", tags=["motown"])
    db.add(name="Metal grind", profile_json=_profile(), artist="Cliff Burton", tags=["metal", "fuzz"])
    db.update(a.id, favorite=True, rating=5)
    assert [r.name for r in db.search("thump")] == ["Motown thump"]
    assert [r.name for r in db.search("fuzz")] == ["Metal grind"]          # text matches tags too
    assert [r.name for r in db.search(tags=["metal", "fuzz"])] == ["Metal grind"]
    assert db.search(tags=["metal", "motown"]) == []
    assert [r.name for r in db.search(favorites_only=True)] == ["Motown thump"]
    assert [r.name for r in db.search(artist="burton")] == ["Metal grind"]
    assert [r.name for r in db.search(min_rating=4)] == ["Motown thump"]
    assert db.all_tags() == ["fuzz", "metal", "motown"]
    assert len(db.search("'; DROP TABLE presets; --")) == 0 and len(db.search()) == 2


def test_db_migrates_from_v1(paths):
    con = sqlite3.connect(paths.root / "presets.db")
    con.executescript(MIGRATIONS[0] + "PRAGMA user_version = 1;")
    con.execute("INSERT INTO presets (name, created_utc, modified_utc, profile_json) VALUES ('old','t','t','{}')")
    con.commit()
    con.close()
    db = PresetDatabase(paths.root)
    assert db.version() == SCHEMA_VERSION
    old = db.search("old")[0]
    assert old.openstudio_name == "" and old.mode == ""


def test_db_refuses_newer_schema(paths):
    con = sqlite3.connect(paths.root / "presets.db")
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.close()
    with pytest.raises(RuntimeError):
        PresetDatabase(paths.root)


def test_delete_only_removes_own_generated_file(paths, tmp_path):
    db = PresetDatabase(paths.root)
    own = paths.presets / "Mine - 001.ospreset"
    own.write_bytes(b"x")
    capture = paths.captures / "amp.nam"
    capture.write_text("{}")
    ir = paths.impulse_responses / "cab.wav"
    ir.write_bytes(b"x")
    library = tmp_path / "OpenStudio_NAM_Rack"
    library.mkdir()
    os_copy = library / "Mine - 001.ospreset"
    os_copy.write_bytes(b"x")
    backup = paths.backups / "ToneMatch Backup.ospreset"
    backup.write_bytes(b"x")

    r1 = db.add(name="Mine", profile_json=_profile(), file_path=own)
    out = db.delete(r1.id)
    assert not own.exists() and any("Deleted" in s for s in out)
    for stray in (capture, ir, os_copy, backup):
        r = db.add(name="Stray", profile_json=_profile(), file_path=stray, template_path=os_copy)
        out = db.delete(r.id)
        assert stray.exists(), stray
        assert any("Kept" in s for s in out)
    assert os_copy.exists() and db.search() == []


def test_is_own_preset_file(paths):
    assert is_own_preset_file(paths.presets / "a.ospreset", paths.root)
    assert not is_own_preset_file(paths.presets / "sub" / "a.ospreset", paths.root)
    assert not is_own_preset_file(paths.presets / "a.nam", paths.root)
    assert not is_own_preset_file(paths.presets / ".." / "captures" / "a.ospreset", paths.root)


# ------------------------------------------------------------------ restore history
def _backup(paths, name, ok=True) -> Path:
    p = paths.backups / f"{name}.ospreset"
    p.write_text("ok" if ok else "bad")
    return p


def _validator(p: Path) -> None:
    if p.read_text() != "ok":
        raise ValueError("corrupt")


def test_history_steps_back_through_every_apply(paths):
    h = RestoreHistory(paths.config / "rh.json", validator=_validator)
    assert h.peek() == (None, [])
    h.push(_backup(paths, "b1"), "A - 001", "Original")
    h.push(_backup(paths, "b2"), "B - 001", "A - 001")
    e, skipped = h.peek()
    assert e.applied_preset == "B - 001" and "'A - 001'" in e.describe() and not skipped
    h.pop(e)
    e, _ = h.peek()
    assert e.previous_preset == "Original"
    h.pop(e)
    assert h.peek()[0] is None and h.depth() == 0


def test_history_skips_missing_or_invalid_backups(paths):
    h = RestoreHistory(paths.config / "rh.json", validator=_validator)
    h.push(_backup(paths, "b1"), "A", "Original")
    h.push(_backup(paths, "b2", ok=False), "B", "A")
    gone = _backup(paths, "b3")
    h.push(gone, "C", "B")
    gone.unlink()
    e, skipped = h.peek()
    assert e.applied_preset == "A" and len(skipped) == 2
    assert "missing" in skipped[0] and "not valid" in skipped[1]
    h.pop(e)  # also drops the unusable newer entries
    assert h.entries() == []


def test_history_survives_restart_and_bad_file(paths):
    f = paths.config / "rh.json"
    RestoreHistory(f).push(_backup(paths, "b1"), "A", None)
    assert RestoreHistory(f).entries()[0].applied_preset == "A"
    assert "the tone that was loaded" in RestoreHistory(f).entries()[0].describe()
    f.write_text("{ not json")
    assert RestoreHistory(f).entries() == []


class _FakeLocator:
    def detect_installation(self):
        from integrations.openstudio_bridge import InstallInfo
        return InstallInfo(True, Path("C:/x/OpenStudio.exe"), "0.1.9.0", "test")

    def find_running(self):
        from integrations.openstudio_bridge import ProcessInfo
        return ProcessInfo(1, Path("C:/x/OpenStudio.exe"), "0.1.9.0")


def test_bridge_restore_without_backup_is_clear(paths):
    from integrations.openstudio_bridge import ApplyOptions, ConnectionStatus, OpenStudioBridge

    bridge = OpenStudioBridge(paths, locator=_FakeLocator(), library_dirs=[])
    r = bridge.restore_previous(ApplyOptions(target_confirmed_by_user=True))
    assert r.status is ConnectionStatus.ERROR and "No valid backup" in r.message


# ------------------------------------------------------------------ profiles + settings
def test_profiles_default_and_samples(paths, tmp_path):
    shipped = tmp_path / "default_equipment.json"
    shipped.write_text(json.dumps({"instrument": "P bass"}))
    legacy = tmp_path / "old.wav"
    legacy.write_bytes(b"x")
    (paths.config / "user_sample.json").write_text(json.dumps({"path": str(legacy)}))
    p = EquipmentProfiles(paths, shipped)
    assert p.names() == ["Default"] and p.equipment()["instrument"] == "P bass"
    assert p.sample() == legacy                      # legacy choice migrated
    p.create("Studio")
    p.set_active("Studio")
    assert p.sample() is None and p.equipment()["instrument"] == "P bass"
    s = tmp_path / "studio.wav"
    s.write_bytes(b"x")
    p.set_sample(s)
    p2 = EquipmentProfiles(paths, shipped)           # persisted
    assert p2.active == "Studio" and p2.sample() == s and p2.sample("Default") == legacy
    p2.rename("Studio", "Live")
    assert p2.active == "Live"
    with pytest.raises(ProfileError):
        p2.create("Live")
    p2.delete("Live")
    assert p2.active == "Default" and s.exists()
    with pytest.raises(ProfileError):
        p2.delete("Default")


def test_settings_defaults_limits_and_persistence(paths, tmp_path):
    shipped = tmp_path / "settings.json"
    shipped.write_text(json.dumps({"matching_intensity_pct": 60, "unknown": 1}))
    s = Settings(paths, shipped)
    assert s.get("matching_intensity_pct") == 60 and s.get("first_run_done") is False
    s.set("step_timeout_s", 20)
    with pytest.raises(ValueError):
        s.set("matching_intensity_pct", 150)
    with pytest.raises(KeyError):
        s.set("nope", 1)
    assert Settings(paths, shipped).get("step_timeout_s") == 20


# ------------------------------------------------------------------ EQ preview
def _sine(f, seconds=1.0):
    t = np.arange(int(SR * seconds)) / SR
    return 0.25 * np.sin(2 * np.pi * f * t)


def _gain_db(x, y):
    n = len(x) // 2
    return 20 * np.log10(np.sqrt(np.mean(y[n:] ** 2)) / np.sqrt(np.mean(x[n:] ** 2)))


def test_eq_preview_bands_move_the_right_frequencies():
    prof = ToneProfile(graphic_eq={250: 6.0, 4000: -6.0})
    x250, x4k, x1k = _sine(250), _sine(4000), _sine(1000)
    assert _gain_db(x250, apply_eq(x250, SR, prof)) == pytest.approx(6.0, abs=0.5)
    assert _gain_db(x4k, apply_eq(x4k, SR, prof)) == pytest.approx(-6.0, abs=0.5)
    assert abs(_gain_db(x1k, apply_eq(x1k, SR, prof))) < 1.5
    off = prof.model_copy(update={"eq_enabled": False})
    assert np.allclose(apply_eq(x250, SR, off), x250)


def test_eq_preview_level_and_peak_limit(tmp_path):
    x = _sine(250) * 3.5  # ~0.9 peak
    src = tmp_path / "dry.wav"
    sf.write(src, x, SR)
    out = render_preview(src, ToneProfile(graphic_eq={250: 12.0}, level_db=6.0), tmp_path / "prev.wav")
    y, _ = sf.read(out)
    assert np.max(np.abs(y)) <= 10 ** (-1 / 20) + 1e-3
