"""MOCKED tests of the apply workflow.

Everything OpenStudio does is simulated by ``FakeOpenStudio`` below. These
tests prove the *ToneMatch AI logic* (ordering, safety checks, verification
rules, error reporting). They do NOT prove that the real OpenStudio UI
responds this way. Real checks live in ``test_windows_integration.py``.
"""
import base64
import json
from pathlib import Path

import pytest

from core.app_paths import AppPaths
from integrations import juce_base64
from integrations.openstudio_bridge import (
    ApplyOptions, ConnectionStatus, ErrorCode, InstallInfo, OpenStudioBridge, ProcessInfo,
)
from integrations.openstudio_selectors import SelectorStore
from tests.fixtures.synthetic_presets import synthetic_bundle

OK = ApplyOptions(target_confirmed_by_user=True)


class FakeLocator:
    def __init__(self, running=True, installed=True):
        self.running, self.installed = running, installed

    def detect_installation(self):
        return InstallInfo(self.installed, Path("C:/Program Files/OpenStudio/OpenStudio.exe"), "0.1.3.0", "installer")

    def find_running(self):
        return ProcessInfo(4242, None, "0.1.3.0") if self.running else None


class FakeOpenStudio:
    """Simulates the OpenStudio Preset Library behaviour read from source."""

    def __init__(self, library: Path, racks=1, transport="idle", dialogs=(), import_result="ok",
                 export_ok=True, write_sidecar=True, active_after=None, missing_card=False):
        self.library, self.racks, self.transport = library, racks, transport
        self.dialogs, self.import_result, self.export_ok = list(dialogs), import_result, export_ok
        self.write_sidecar, self.active_after, self.missing_card = write_sidecar, active_after, missing_card
        self.active = ("Factory Clean", False)
        self.calls: list[str] = []
        self._pending_file: Path | None = None
        self._pending_name: str | None = None
        self._mode = None

    # UiDriver protocol
    def rack_windows(self, pid):
        return [f"rack{i}" for i in range(self.racks)]

    def unexpected_dialogs(self, pid, allowed):
        return [d for d in self.dialogs if d not in allowed]

    def transport_state(self, pid):
        return self.transport

    def read_active_preset(self, rack):
        return self.active

    def open_preset_library(self, rack, timeout):
        self.calls.append("open_library")

    def click_library_button(self, rack, key, timeout):
        self.calls.append(key)
        self._mode = "import" if key == "library_import" else "export"

    def submit_file_dialog(self, pid, dialog_key, path, timeout):
        self.calls.append(f"file:{dialog_key}")
        self._pending_file = Path(path)
        if dialog_key == "export_file_dialog" and self.export_ok:
            Path(path).write_text(json.dumps(synthetic_bundle(self._pending_name or "backup")))

    def confirm_name_prompt(self, rack, key, name, timeout):
        self.calls.append(f"name:{name}")
        self._pending_name = name

    def wait_library_status(self, rack, action, name, timeout):
        if action == "export":
            return (True, f"Exported {name}") if self.export_ok else (False, "Preset could not be exported")
        if self.import_result != "ok":
            return False, self.import_result
        bundle = json.loads(self._pending_file.read_text())
        text = bundle["state"]["dataBase64"]
        payload = juce_base64.decode(text) if juce_base64.looks_like_juce(text) else base64.b64decode(text)
        self.library.mkdir(parents=True, exist_ok=True)
        target = self.library / f"{name}.ospreset"
        target.write_bytes(payload)
        if self.write_sidecar:
            Path(str(target) + ".metadata.json").write_text(json.dumps(
                {"kind": "openstudio.namRackPresetMetadata", "metadata": {"sourcePath": str(self._pending_file)}}))
        self.active = self.active_after or (name, False)
        return True, f"Imported {name}"

    def missing_asset_prompt_visible(self, rack):
        return self.missing_card

    def close_preset_library(self, rack, timeout):
        self.calls.append("close_library")


@pytest.fixture
def env(tmp_path):
    paths = AppPaths(tmp_path / "data").ensure()
    store = SelectorStore("0.1.3.0")
    for k in ("rack_window", "open_preset_manager", "library_import", "import_file_dialog"):
        store.confirmed[k] = True
    store.save(paths.config)
    preset = tmp_path / "in.ospreset"
    preset.write_text(json.dumps(synthetic_bundle("Muse - Hysteria")))
    return paths, tmp_path / "library", preset


def make(paths, library, **fake_kw):
    fake = FakeOpenStudio(library, **fake_kw)
    bridge = OpenStudioBridge(paths, locator=FakeLocator(), driver_factory=lambda s: fake, library_dirs=[library])
    return bridge, fake


def test_happy_path_applies_and_verifies(env):
    paths, library, preset = env
    bridge, fake = make(paths, library)
    r = bridge.apply_preset(preset, OK)
    assert r.status is ConnectionStatus.APPLIED, r.message
    assert r.preset_name == "Muse - Hysteria - 001"
    assert r.backup_file and r.backup_file.parent == paths.backups
    # backup happens before import; import goes through the library UI
    assert fake.calls.index("library_export_current") < fake.calls.index("library_import")
    assert "file:import_file_dialog" in fake.calls and fake.calls[-1] == "close_library"


def test_unique_name_skips_existing_library_preset(env):
    paths, library, preset = env
    library.mkdir()
    (library / "Muse - Hysteria - 001.ospreset").write_bytes(b"user preset")
    bridge, _ = make(paths, library)
    r = bridge.apply_preset(preset, OK)
    assert r.preset_name == "Muse - Hysteria - 002"
    assert (library / "Muse - Hysteria - 001.ospreset").read_bytes() == b"user preset"


@pytest.mark.parametrize("kw,opts,code", [
    ({"racks": 0}, OK, ErrorCode.NO_RACK),
    ({"racks": 2}, OK, ErrorCode.MULTIPLE_RACKS),
    ({}, ApplyOptions(), ErrorCode.TARGET_UNCONFIRMED),
    ({"transport": "active"}, OK, ErrorCode.ACTIVE_TRANSPORT),
    ({"transport": "unknown"}, OK, ErrorCode.TRANSPORT_UNKNOWN),
    ({"dialogs": ["Save changes?"]}, OK, ErrorCode.UNKNOWN_DIALOG),
    ({"export_ok": False}, OK, ErrorCode.BACKUP_FAILED),
    ({"import_result": "Preset file is not a NAM Rack bundle"}, OK, ErrorCode.IMPORT_FAILED),
])
def test_preflight_and_failures_stop_before_import(env, kw, opts, code):
    paths, library, preset = env
    bridge, fake = make(paths, library, **kw)
    r = bridge.apply_preset(preset, opts)
    assert r.status is ConnectionStatus.ERROR and r.error_code is code, r.message
    if code is not ErrorCode.IMPORT_FAILED:
        assert "library_import" not in fake.calls


def test_unknown_transport_allowed_after_user_confirms(env):
    paths, library, preset = env
    bridge, _ = make(paths, library, transport="unknown")
    r = bridge.apply_preset(preset, ApplyOptions(target_confirmed_by_user=True, transport_confirmed_safe=True))
    assert r.status is ConnectionStatus.APPLIED


def test_backup_failure_can_be_overridden_with_warning(env):
    paths, library, preset = env
    bridge, _ = make(paths, library, export_ok=False)
    r = bridge.apply_preset(preset, ApplyOptions(target_confirmed_by_user=True, allow_without_backup=True))
    assert r.status is ConnectionStatus.APPLIED and any("No rollback" in w for w in r.warnings)


@pytest.mark.parametrize("kw", [
    {"write_sidecar": False},
    {"active_after": ("Something Else", False)},
    {"active_after": ("Muse - Hysteria - 001", True)},  # dirty marker
    {"missing_card": True},
])
def test_partial_evidence_is_verification_required_never_applied(env, kw):
    paths, library, preset = env
    bridge, _ = make(paths, library, **kw)
    r = bridge.apply_preset(preset, OK)
    assert r.status is ConnectionStatus.VERIFICATION_REQUIRED, r.message


def test_invalid_and_missing_asset_presets_rejected_without_ui(env, tmp_path):
    paths, library, _ = env
    bad = tmp_path / "bad.ospreset"
    bad.write_text("{}")
    bridge, fake = make(paths, library)
    assert bridge.apply_preset(bad, OK).error_code is ErrorCode.INVALID_PRESET
    missing = tmp_path / "m.ospreset"
    missing.write_text(json.dumps(synthetic_bundle(amp_path=str(tmp_path / "gone.nam"))))
    assert bridge.apply_preset(missing, OK).error_code is ErrorCode.MISSING_ASSET
    assert fake.calls == []


def test_not_running_and_not_calibrated(env):
    paths, library, preset = env
    bridge = OpenStudioBridge(paths, locator=FakeLocator(running=False), driver_factory=lambda s: None, library_dirs=[library])
    assert bridge.apply_preset(preset, OK).error_code is ErrorCode.NOT_RUNNING
    for f in paths.config.glob("selectors-*.json"):
        f.unlink()
    bridge, _ = make(paths, library)
    r = bridge.apply_preset(preset, OK)
    assert r.status is ConnectionStatus.CALIBRATION_REQUIRED


def test_restore_previous_imports_latest_backup(env):
    paths, library, preset = env
    bridge, fake = make(paths, library)
    first = bridge.apply_preset(preset, OK)
    r = bridge.restore_previous(OK)
    assert r.status is ConnectionStatus.APPLIED, r.message
    assert r.preset_name.startswith("ToneMatch Restore")
    assert fake.calls.count("library_export_current") == 1  # restore does not re-backup
    assert first.backup_file.exists()


def test_restore_steps_back_through_two_applies(env, tmp_path):
    paths, library, preset = env
    bridge, fake = make(paths, library)
    first = bridge.apply_preset(preset, OK)           # Factory Clean -> Muse - Hysteria - 001
    assert first.previous_preset == "Factory Clean"
    second = bridge.apply_preset(preset, OK)          # -> Muse - Hysteria - 002
    assert second.previous_preset == "Muse - Hysteria - 001"
    entry, _ = bridge.next_restore()
    assert entry.backup_file == str(second.backup_file)
    r1 = bridge.restore_previous(OK)
    assert r1.status is ConnectionStatus.APPLIED and "'Muse - Hysteria - 001'" in r1.message
    assert r1.restored_entry.backup_file == str(second.backup_file)
    r2 = bridge.restore_previous(OK)
    assert r2.status is ConnectionStatus.APPLIED and "'Factory Clean'" in r2.message
    assert r2.restored_entry.backup_file == str(first.backup_file)
    assert fake.calls.count("library_export_current") == 2   # one backup per Apply, none per Restore
    r3 = bridge.restore_previous(OK)
    assert r3.error_code is ErrorCode.ROLLBACK_FAILED and "No valid backup" in r3.message


def test_failed_restore_keeps_entry(env):
    paths, library, preset = env
    bridge, fake = make(paths, library)
    bridge.apply_preset(preset, OK)
    fake.import_result = "Preset could not be imported"
    assert bridge.restore_previous(OK).status is ConnectionStatus.ERROR
    assert bridge.history.depth() == 1


def test_restore_without_backup_reports_limitation(env):
    paths, library, _ = env
    bridge, _ = make(paths, library)
    r = bridge.restore_previous(OK)
    assert r.error_code is ErrorCode.ROLLBACK_FAILED and r.status is ConnectionStatus.ERROR


def test_applies_are_serialized(env):
    paths, library, preset = env
    bridge, _ = make(paths, library)
    bridge._lock.acquire()
    try:
        assert bridge.apply_preset(preset, OK).error_code is ErrorCode.BUSY
    finally:
        bridge._lock.release()


# ---------------------------------------------------------------- Phase 2: EQ value verification
from integrations.openstudio_validator import SliderReading, match_eq_sliders  # noqa: E402
from integrations.tone_translation import generate_from_template  # noqa: E402
from core.tone_profile import ToneProfile  # noqa: E402
from integrations.openstudio_preset import load_preset  # noqa: E402


def generated(tmp_path, paths):
    gen = generate_from_template(ToneProfile(graphic_eq={125: 6, 2000: -6}), load_preset(tmp_path / "in.ospreset"), "Gen")
    return gen, gen.save(paths.presets)


def test_generated_preset_values_verified_in_library(env, tmp_path):
    paths, library, _ = env
    gen, path = generated(tmp_path, paths)
    bridge, _ = make(paths, library)
    r = bridge.apply_preset(path, OK, display_stem="Gen", expected_values=gen.requested)
    assert r.status is ConnectionStatus.APPLIED, r.message
    assert len(r.library_checks) == 13 and all(c.ok for c in r.library_checks)
    assert any("eq125Db: requested 6" in s and "[OK]" in s for s in r.steps)
    assert r.other_differences == []


def test_library_value_mismatch_is_verification_required(env, tmp_path):
    paths, library, _ = env
    gen, path = generated(tmp_path, paths)
    bridge, _ = make(paths, library)
    wrong = dict(gen.requested, eq125Db=3.0)
    r = bridge.apply_preset(path, OK, display_stem="Gen", expected_values=wrong)
    assert r.status is ConnectionStatus.VERIFICATION_REQUIRED
    assert "MISMATCH" in r.message


class SliderFake(FakeOpenStudio):
    def __init__(self, library, sliders):
        super().__init__(library)
        self.sliders = sliders

    def read_eq_controls(self, rack, timeout):
        self.calls.append("read_eq")
        return self.sliders


def test_ui_readback_ok_mismatch_and_unreadable(env, tmp_path):
    paths, library, _ = env
    gen, path = generated(tmp_path, paths)
    opts = ApplyOptions(target_confirmed_by_user=True, read_eq_from_ui=True)
    good = [SliderReading("125 Hz", 6.0, -12, 12), SliderReading("2 kHz", -6.0, -12, 12)]
    fake = SliderFake(library, good)
    bridge = OpenStudioBridge(paths, locator=FakeLocator(), driver_factory=lambda s: fake, library_dirs=[library])
    r = bridge.apply_preset(path, opts, display_stem="Gen", expected_values=gen.requested)
    assert r.status is ConnectionStatus.APPLIED, r.message
    checks = {c.param: c for c in r.ui_checks}
    assert checks["eq125Db"].ok and checks["eq2kDb"].ok and not checks["eq65Db"].readable
    fake.sliders = [SliderReading("125 Hz", 0.0, -12, 12)]
    r = bridge.apply_preset(path, opts, display_stem="Gen", expected_values=gen.requested)
    assert r.status is ConnectionStatus.VERIFICATION_REQUIRED


def test_slider_matching_ignores_main_page_controls():
    readings = [SliderReading("Input", 0, -24, 24), SliderReading("Output", 0, -24, 24),
                SliderReading("Doubler Mix", 0.1, 0, 1), SliderReading("65 Hz", 1, -12, 12),
                SliderReading("1k", 2, -12, 12), SliderReading("16 kHz", 3, -12, 12),
                SliderReading("HPF", 0, 0, 500), SliderReading("EQ Level", 1, -12, 12)]
    m = match_eq_sliders(readings)
    assert {k: v.name for k, v in m.items()} == {
        "eq65Db": "65 Hz", "eq1kDb": "1k", "eq16kDb": "16 kHz", "eqHPFHz": "HPF", "eqLevelDb": "EQ Level"}
