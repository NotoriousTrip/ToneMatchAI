import json

from integrations.openstudio_validator import candidate_library_dirs, verify_library_import
from tests.fixtures.synthetic_presets import synthetic_library_bytes, synthetic_tree


def test_candidate_dirs(tmp_path):
    pkg = tmp_path / "local" / "Packages" / "SouravDas.OpenStudio_abc123" / "LocalCache" / "Roaming"
    pkg.mkdir(parents=True)
    dirs = candidate_library_dirs({"APPDATA": str(tmp_path / "roaming"), "LOCALAPPDATA": str(tmp_path / "local")})
    assert dirs[0] == tmp_path / "roaming" / "OpenStudio" / "Presets" / "OpenStudio_NAM_Rack"
    assert dirs[1] == pkg / "OpenStudio" / "Presets" / "OpenStudio_NAM_Rack"


def test_verify_detects_param_mismatch_and_case_insensitive_name(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "my tone - 001.ospreset").write_bytes(synthetic_library_bytes())
    src = tmp_path / "staged.ospreset"
    (lib / "my tone - 001.ospreset.metadata.json").write_text(json.dumps({"metadata": {"sourcePath": str(src)}}))
    expected = synthetic_tree()
    assert verify_library_import("My Tone - 001", src, [lib], expected).ok
    expected.set("eq65Db", 4.0)
    v = verify_library_import("My Tone - 001", src, [lib], expected)
    assert not v.ok and v.mismatched_params
