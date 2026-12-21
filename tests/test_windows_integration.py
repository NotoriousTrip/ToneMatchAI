"""REAL Windows integration tests (not mocked).

Skipped unless ``TONEMATCH_RUN_INTEGRATION=1`` on Windows with OpenStudio
running, exactly one NAM Rack window open on a bass track, transport
stopped, and ``TONEMATCH_TEST_PRESET`` pointing at a real exported preset.
They really import a preset into OpenStudio's library (under a unique
"... - NNN" name) and then restore the previous tone.
"""
import os
import sys
from pathlib import Path

import pytest

from core.app_paths import AppPaths
from integrations.openstudio_bridge import ApplyOptions, ConnectionStatus, OpenStudioBridge, calibrate

pytestmark = [
    pytest.mark.windows_integration,
    pytest.mark.skipif(
        sys.platform != "win32" or os.environ.get("TONEMATCH_RUN_INTEGRATION") != "1",
        reason="real OpenStudio integration test; set TONEMATCH_RUN_INTEGRATION=1 on Windows",
    ),
]


def test_calibration_confirms_selectors():
    steps = calibrate(AppPaths.default().ensure())
    failed = [s for s in steps if not s.ok]
    assert not failed, failed


def test_apply_then_restore_real_preset():
    preset = Path(os.environ["TONEMATCH_TEST_PRESET"])
    bridge = OpenStudioBridge(AppPaths.default())
    opts = ApplyOptions(target_confirmed_by_user=True)
    applied = bridge.apply_preset(preset, opts)
    assert applied.status is ConnectionStatus.APPLIED, (applied.message, applied.steps)
    restored = bridge.restore_previous(opts)
    assert restored.status is ConnectionStatus.APPLIED, (restored.message, restored.steps)
