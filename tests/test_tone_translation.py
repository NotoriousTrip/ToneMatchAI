"""Template-based generation: ToneProfile + template preset -> import bundle."""
import json
from pathlib import Path

import pytest

from core.tone_profile import ToneProfile
from integrations import juce_base64
from integrations.juce_valuetree import read_value_tree, write_value_tree
from integrations.openstudio_preset import PresetFormatError, UnsupportedPresetVersion, load_preset
from integrations.tone_translation import (
    MAPPED_PARAM_IDS, changed_properties, generate_from_template, profile_to_param_values,
)
from tests.fixtures.synthetic_presets import synthetic_bundle, synthetic_library_bytes

REAL_TEMPLATE = Path(__file__).parent / "fixtures" / "real" / "bass_template.ospreset"
TEST_PROFILE = ToneProfile(graphic_eq={125: 6, 2000: -6}, eq_enabled=True)


def lib_template(tmp_path, **kw):
    p = tmp_path / "Bass preset.ospreset"
    p.write_bytes(synthetic_library_bytes(**kw))
    return load_preset(p)


def stored_bytes(bundle: bytes) -> bytes:
    doc = json.loads(bundle)
    text = doc["state"]["dataBase64"]
    assert juce_base64.looks_like_juce(text)  # 0.1.09 needs JUCE MemoryBlock text
    return juce_base64.decode(text)


def test_param_values_cover_exactly_the_verified_ids():
    v = profile_to_param_values(ToneProfile(hpf_hz=None, lpf_hz=None, eq_enabled=False))
    assert set(v) == set(MAPPED_PARAM_IDS)
    assert v["eqHPFHz"] == 0.0 and v["eqLPFHz"] == 24000.0 and v["eqEnabled"] == 0.0
    v = profile_to_param_values(ToneProfile(hpf_hz=40, lpf_hz=9000))
    assert v["eqHPFHz"] == 40.0 and v["eqLPFHz"] == 9000.0 and v["eqEnabled"] == 1.0


def test_only_differing_eq_fields_change_rest_byte_identical(tmp_path):
    tpl = lib_template(tmp_path)
    gen = generate_from_template(TEST_PROFILE, tpl, "Test EQ")
    assert sorted(c.id for c in gen.changes) == ["eq125Db", "eq2kDb", "eqEnabled"]
    assert changed_properties(tpl.tree, gen.tree) == ["eq125Db", "eq2kDb", "eqEnabled"]
    # the LastActive helpers stay as in the template
    assert gen.tree.get("eqHPFLastActiveHz") == tpl.tree.get("eqHPFLastActiveHz")
    raw = stored_bytes(gen.bundle)
    restored = read_value_tree(raw)
    for pid in ("eq125Db", "eq2kDb", "eqEnabled"):
        restored.set(pid, tpl.tree.get(pid))
    assert write_value_tree(restored) == tpl.raw_payload  # everything else is byte-identical
    doc = json.loads(gen.bundle)
    assert doc["kind"] == "openstudio.namRackPreset" and doc["presetName"] == "Test EQ"
    assert "ToneMatch AI" in doc["metadata"]["notes"]


def test_flat_profile_on_flat_template_changes_only_enable(tmp_path):
    tpl = lib_template(tmp_path)
    gen = generate_from_template(ToneProfile(), tpl, "Flat")
    assert [c.id for c in gen.changes] == ["eqEnabled"]
    gen = generate_from_template(ToneProfile(eq_enabled=False), tpl, "Flat off")
    assert gen.changes == [] and stored_bytes(gen.bundle) == tpl.raw_payload


def test_filters_written_without_touching_last_active(tmp_path):
    tpl = lib_template(tmp_path)
    gen = generate_from_template(ToneProfile(hpf_hz=45, lpf_hz=8000), tpl, "Filters")
    assert gen.tree.get("eqHPFHz") == 45.0 and gen.tree.get("eqLPFHz") == 8000.0
    assert gen.tree.get("eqHPFLastActiveHz") == 80.0 and gen.tree.get("eqLPFLastActiveHz") == 12000.0


def test_unmapped_fields_reported(tmp_path):
    gen = generate_from_template(ToneProfile(output_gain_db=3), lib_template(tmp_path), "X")
    assert [u.name for u in gen.unmapped] == ["output_gain_db"]
    assert "not applied" in str(gen.unmapped[0])
    assert any("low shelf" in n for n in gen.notes)  # bass template


def test_stored_bundle_template_keeps_unknown_keys(tmp_path):
    p = tmp_path / "b.ospreset"
    p.write_text(json.dumps(synthetic_bundle("Old")))
    tpl = load_preset(p)
    gen = generate_from_template(TEST_PROFILE, tpl, "New")
    doc = json.loads(gen.bundle)
    assert doc["unknownTopLevel"] == {"preserve": True} and doc["presetName"] == "New"
    assert read_value_tree(stored_bytes(gen.bundle)).get("eq125Db") == 6.0


def test_rejects_unusable_templates(tmp_path):
    with pytest.raises(UnsupportedPresetVersion):
        generate_from_template(TEST_PROFILE, lib_template(tmp_path, dsp_version=21), "X")
    p = tmp_path / "portable.ospreset"
    doc = synthetic_bundle()
    doc["state"] = {"params": {}}
    p.write_text(json.dumps(doc))
    with pytest.raises(PresetFormatError, match="Export Current"):
        generate_from_template(TEST_PROFILE, load_preset(p), "X")


def test_save_never_overwrites(tmp_path):
    gen = generate_from_template(TEST_PROFILE, lib_template(tmp_path), "Same")
    a = gen.save(tmp_path / "out")
    b = gen.save(tmp_path / "out")
    assert a != b and a.read_bytes() == b.read_bytes()
    assert load_preset(a).tree.get("eq125Db") == 6.0


@pytest.mark.skipif(not REAL_TEMPLATE.is_file(), reason="real OpenStudio preset not present")
def test_real_openstudio_bass_template(tmp_path):
    tpl = load_preset(REAL_TEMPLATE)
    assert tpl.is_editable and tpl.instrument_profile == "bass"
    assert write_value_tree(tpl.tree) == tpl.raw_payload  # reader/writer round trip on a real file
    gen = generate_from_template(TEST_PROFILE, tpl, "Real EQ")
    assert set(changed_properties(tpl.tree, gen.tree)) <= {"eq125Db", "eq2kDb", "eqEnabled"}
    reloaded = load_preset(gen.save(tmp_path))
    assert reloaded.tree.get("eq125Db") == 6.0 and reloaded.tree.get("eq2kDb") == -6.0
    assert reloaded.tree.get("eqEnabled") == 1.0
    assert len(reloaded.tree.properties) == len(tpl.tree.properties)
