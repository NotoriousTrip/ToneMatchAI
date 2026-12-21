"""Tests for integrations/openstudio_preset.py using SYNTHETIC presets."""
import base64
import json

import pytest

from integrations import juce_base64
from integrations.juce_valuetree import ValueTree, read_value_tree, write_value_tree
from integrations.openstudio_preset import (
    PresetForm, PresetFormatError, UnsupportedPresetVersion, apply_graphic_eq,
    build_import_bundle, load_preset, save_import_bundle,
)
from tests.fixtures.synthetic_presets import synthetic_bundle, synthetic_library_bytes


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return p


def test_load_library_binary(tmp_path):
    p = write(tmp_path, "Lib Tone.ospreset", synthetic_library_bytes())
    lp = load_preset(p)
    assert lp.form is PresetForm.LIBRARY_BINARY
    assert lp.preset_name == "Lib Tone"
    assert lp.dsp_version == 20 and lp.instrument_profile == "bass" and lp.is_editable


def test_load_stored_bundle(tmp_path):
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle("My Bass")))
    assert lp.form is PresetForm.BUNDLE_STORED and lp.preset_name == "My Bass"
    assert lp.tree.get("ampGainDb") == 3.5


def test_portable_bundle_is_import_only(tmp_path):
    doc = synthetic_bundle()
    doc["state"] = {"params": {"eq65Db": 1}}
    lp = load_preset(write(tmp_path, "p.ospreset", doc))
    assert lp.form is PresetForm.BUNDLE_PORTABLE and lp.tree is None
    assert any("portable" in w for w in lp.warnings)
    with pytest.raises(PresetFormatError):
        apply_graphic_eq(lp, band_gains_db={65: 1})


@pytest.mark.parametrize("payload,msg", [
    ({"kind": "other", "state": {}}, "not a NAM Rack bundle"),
    ({"kind": "openstudio.namRackPreset"}, "no 'state'"),
    ({"kind": "openstudio.namRackPreset", "state": {"format": "openstudio.ospreset.base64", "dataBase64": "!!"}}, "base64"),
    ({"pluginName": "OpenStudio EQ", "state": {}}, "pluginName"),
])
def test_invalid_bundles(tmp_path, payload, msg):
    with pytest.raises(PresetFormatError, match=msg):
        load_preset(write(tmp_path, "x.ospreset", payload))


def test_renamed_arbitrary_json_or_wrong_tree_rejected(tmp_path):
    with pytest.raises(PresetFormatError):
        load_preset(write(tmp_path, "x.ospreset", b"not json not tree"))
    eq_tree = write_value_tree(ValueTree("OpenStudioEQ", {"a": 1.0}))
    with pytest.raises(PresetFormatError, match="OpenStudioEQ"):
        load_preset(write(tmp_path, "eq.ospreset", eq_tree))
    with pytest.raises(PresetFormatError, match="extension"):
        load_preset(write(tmp_path, "x.json", synthetic_bundle()))


def test_wrap_library_binary_matches_openstudio_export_shape(tmp_path):
    raw = synthetic_library_bytes()
    lp = load_preset(write(tmp_path, "t.ospreset", raw))
    doc = json.loads(build_import_bundle(lp, "Muse - Hysteria - Bass - 001"))
    assert doc["kind"] == "openstudio.namRackPreset" and doc["schemaVersion"] == 1
    assert doc["pluginName"] == "OpenStudio NAM Rack"
    assert doc["state"]["format"] == "openstudio.ospreset.base64"
    # JUCE MemoryBlock text, as in a real OpenStudio 0.1.09 export; bytes untouched
    assert juce_base64.decode(doc["state"]["dataBase64"]) == raw


def test_bundle_rename_preserves_unknown_fields(tmp_path):
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle("Old")))
    doc = json.loads(build_import_bundle(lp, 'New:Name?'))
    assert doc["presetName"] == "New Name"
    assert doc["unknownTopLevel"] == {"preserve": True}
    assert doc["state"] == lp.bundle["state"]


def test_graphic_eq_edit_validates_and_preserves(tmp_path):
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle()))
    tree, changes = apply_graphic_eq(lp, band_gains_db={65: 2, 250: -20, 16000: -6}, hpf_hz=35, lpf_hz=30000, enabled=True)
    assert tree.get("eq65Db") == 2.0 and tree.get("eq250Db") == -12.0
    assert [c.id for c in changes if c.clamped] == ["eq250Db"]
    assert tree.get("eqHPFHz") == 35.0 and tree.get("eqHPFLastActiveHz") == 35.0
    assert tree.get("eqLPFHz") == 24000.0 and tree.get("eqEnabled") == 1.0
    assert tree.get("someFutureField") == "keep me"
    assert list(tree.properties) == list(lp.tree.properties)  # order kept
    assert lp.tree.get("eq65Db") == 0.0  # original untouched
    doc = json.loads(build_import_bundle(lp, "Edited", tree=tree))
    assert read_value_tree(juce_base64.decode(doc["state"]["dataBase64"])).get("eq65Db") == 2.0


def test_juce_base64_matches_juce_layout():
    # Hand-checked against JUCE MemoryBlock::toBase64Encoding bit order.
    assert juce_base64.encode(b"") == "0."
    assert juce_base64.encode(b"\x00") == "1..."
    assert juce_base64.encode(b"\x01") == "1.A."
    assert juce_base64.encode(b"\xff") == "1.+C"  # low 6 bits = 63 '+', top 2 bits = 3 'C'
    for data in (b"OpenStudioNAMRack\x00", bytes(range(256))):
        assert juce_base64.decode(juce_base64.encode(data)) == data
    with pytest.raises(ValueError):
        juce_base64.decode("3.AB")  # length mismatch


def test_loads_juce_encoded_stored_bundle(tmp_path):
    raw = synthetic_library_bytes()
    doc = synthetic_bundle()
    doc["state"]["dataBase64"] = juce_base64.encode(raw)
    lp = load_preset(write(tmp_path, "j.ospreset", doc))
    assert lp.raw_payload == raw


def test_graphic_eq_rejects_bad_input(tmp_path):
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle()))
    with pytest.raises(ValueError):
        apply_graphic_eq(lp, band_gains_db={100: 1})
    with pytest.raises(ValueError):
        apply_graphic_eq(lp, band_gains_db={65: float("nan")})


def test_unverified_version_blocks_editing_not_import(tmp_path):
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle(dsp_version=21)))
    assert any("21" in w for w in lp.warnings)
    with pytest.raises(UnsupportedPresetVersion):
        apply_graphic_eq(lp, band_gains_db={65: 1})
    assert build_import_bundle(lp, "Still importable")


def test_asset_references(tmp_path):
    amp = tmp_path / "amp.nam"
    amp.write_bytes(b"{}")
    lp = load_preset(write(tmp_path, "b.ospreset", synthetic_bundle(amp_path=str(amp), cab_path=str(tmp_path / "no.wav"))))
    refs = {r.role: r.exists for r in lp.asset_references()}
    assert refs == {"amp_capture": True, "cabinet_ir": False}


def test_save_never_overwrites(tmp_path):
    a = save_import_bundle(tmp_path, "Muse - Hysteria - Bass", b"{}")
    b = save_import_bundle(tmp_path, "Muse - Hysteria - Bass", b"{}")
    assert a.name == "Muse - Hysteria - Bass - 001.ospreset"
    assert b.name == "Muse - Hysteria - Bass - 002.ospreset"
