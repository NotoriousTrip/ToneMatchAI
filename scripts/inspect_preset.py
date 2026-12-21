"""Print what is inside an OpenStudio NAM Rack ``.ospreset`` (either form).

Usage::

    python scripts/inspect_preset.py "C:\\path\\to\\My Tone.ospreset"
    python scripts/inspect_preset.py preset.ospreset --all     # every property

Works on any OS. Use it on a real preset exported from your OpenStudio to
confirm the parameter ids and versions before Phase 2.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integrations.openstudio_preset import VERIFIED_PARAMS, PresetFormatError, load_preset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--all", action="store_true", help="print every property")
    args = parser.parse_args()
    try:
        loaded = load_preset(args.path)
    except PresetFormatError as exc:
        print(f"NOT A USABLE NAM RACK PRESET: {exc}")
        return 1
    print(f"Form:            {loaded.form.value}")
    print(f"Preset name:     {loaded.preset_name}")
    print(f"DSP version:     {loaded.dsp_version}")
    print(f"State version:   {loaded.tone_preset_state_version}")
    print(f"Profile:         {loaded.instrument_profile}")
    print(f"Editable:        {loaded.is_editable}")
    if loaded.bundle:
        print(f"Bundle keys:     {sorted(loaded.bundle)}")
    for ref in loaded.asset_references():
        print(f"{ref.role:15s}  {'OK     ' if ref.exists else 'MISSING'}  {ref.path}")
    for w in loaded.warnings:
        print(f"WARNING: {w}")
    if loaded.tree is not None:
        print("\nVerified parameters:")
        for pid in VERIFIED_PARAMS:
            print(f"  {pid:14s} = {loaded.tree.get(pid)!r}")
        if args.all:
            print("\nAll properties:")
            for k, v in loaded.tree.properties.items():
                text = repr(v)
                print(f"  {k} = {text[:200]}{'…' if len(text) > 200 else ''}")
            print(f"Children: {[c.type for c in loaded.tree.children]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
