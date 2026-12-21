"""SYNTHETIC test presets.

These are NOT real OpenStudio exports. They are built in memory from the
property names and types found in OpenStudio's source
(``OpenStudioNAMRack::getStateInformation``) so the code can be tested
without Windows. Phase 2 must re-run the tests against a real exported preset
placed in ``tests/fixtures/real/``.
"""
from __future__ import annotations

import base64
import json

from integrations.juce_valuetree import ValueTree, write_value_tree


def synthetic_tree(dsp_version: int = 20, profile: float = 1.0, amp_path: str = "", cab_path: str = "") -> ValueTree:
    t = ValueTree("OpenStudioNAMRack")
    t.properties.update({
        "namEffectsDspVersion": dsp_version,          # int, as JUCE writes a C++ int
        "instrumentProfile": profile,                 # double
        "inputTrimDb": 0.0,
        "compressorEnabled": 0.0,
        "ampGainDb": 3.5,
        "eq65Db": 0.0, "eq125Db": 0.0, "eq250Db": 0.0, "eq500Db": 0.0, "eq1kDb": 0.0,
        "eq2kDb": 0.0, "eq4kDb": 0.0, "eq8kDb": 0.0, "eq16kDb": 0.0,
        "eqHPFHz": 0.0, "eqLPFHz": 24000.0, "eqHPFLastActiveHz": 80.0, "eqLPFLastActiveHz": 12000.0,
        "eqLevelDb": 0.0, "cabRequestedEnabled": True, "cabEnabled": 1.0, "eqEnabled": 0.0,
        "outputTrimDb": 0.0,
        "pedalModelPath": "", "ampModelPath": amp_path, "cabIRPath": cab_path,
        "uiStateJSON": json.dumps({"namActivePresetName": "Synthetic"}),
        "someFutureField": "keep me",
        "tonePresetStateVersion": 1,
    })
    return t


def synthetic_library_bytes(**kw) -> bytes:
    return write_value_tree(synthetic_tree(**kw))


def synthetic_bundle(name: str = "Synthetic Bass", **kw) -> dict:
    return {
        "schemaVersion": 1,
        "kind": "openstudio.namRackPreset",
        "app": "OpenStudio",
        "appVersion": "0.1.03",
        "pluginName": "OpenStudio NAM Rack",
        "presetName": name,
        "exportedAt": "2026-12-11T00:00:00.000Z",
        "metadata": {"folder": "Studio", "tags": ["bass"]},
        "unknownTopLevel": {"preserve": True},
        "state": {
            "format": "openstudio.ospreset.base64",
            "dataBase64": base64.b64encode(synthetic_library_bytes(**kw)).decode(),
        },
    }
