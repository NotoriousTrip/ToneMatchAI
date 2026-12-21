"""Read-only Windows UI Automation inspector for OpenStudio.

What it is
----------
A command-line tool that lists the controls OpenStudio exposes to Windows
UI Automation, so we can see which buttons, text boxes and labels
ToneMatch AI can reach. It never clicks or types.

How it works
------------
It finds ``OpenStudio.exe`` with psutil, asks pywinauto (``uia`` backend)
for every top-level window of that process, and walks each window's
element tree, printing control type, name (accessible label), automation id
and class. With ``--check-selectors`` it also reports whether each selector
in ``integrations/openstudio_selectors.py`` matches exactly one element.

Usage (in a terminal, from the ToneMatchAI folder)::

    python scripts/inspect_openstudio.py                       # all windows, depth 12
    python scripts/inspect_openstudio.py --window "NAM Rack"   # only the rack window
    python scripts/inspect_openstudio.py --types Button,Edit,ComboBox,Text
    python scripts/inspect_openstudio.py --check-selectors
    python scripts/inspect_openstudio.py --json out.json

Output stays on your computer. Window names can contain your project or
preset names; review the file before sharing it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integrations.openstudio_selectors import DEFAULT_SELECTORS, find_descendants  # noqa: E402


def find_pid() -> int | None:
    import psutil

    for proc in psutil.process_iter(["pid", "name"]):
        if (proc.info.get("name") or "").lower() == "openstudio.exe":
            return proc.info["pid"]
    return None


def walk(element, depth: int, max_depth: int, types: set[str] | None, out: list[dict]) -> None:
    info = element.element_info
    record = {
        "depth": depth,
        "control_type": info.control_type,
        "name": info.name,
        "auto_id": info.automation_id,
        "class_name": info.class_name,
        "enabled": getattr(info, "enabled", None),
        "visible": getattr(info, "visible", None),
    }
    if types is None or info.control_type in types:
        out.append(record)
    if depth >= max_depth:
        return
    try:
        children = element.children()
    except Exception:  # noqa: BLE001
        return
    for child in children:
        walk(child, depth + 1, max_depth, types, out)


def main() -> int:
    if sys.platform != "win32":
        print("This inspector needs Windows (UI Automation).", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--window", help="only windows whose title contains this text")
    parser.add_argument("--depth", type=int, default=12)
    parser.add_argument("--types", help="comma-separated UIA control types to print")
    parser.add_argument("--json", type=Path, help="also write results to this JSON file")
    parser.add_argument("--check-selectors", action="store_true")
    args = parser.parse_args()

    from pywinauto import Desktop

    pid = find_pid()
    if pid is None:
        print("OpenStudio.exe is not running.")
        return 1
    desktop = Desktop(backend="uia")
    windows = [w for w in desktop.windows(process=pid, visible_only=True)
               if not args.window or args.window.lower() in (w.window_text() or "").lower()]
    print(f"OpenStudio pid {pid}: {len(windows)} matching top-level window(s)")
    types = set(t.strip() for t in args.types.split(",")) if args.types else None

    report: dict = {"pid": pid, "windows": []}
    for win in windows:
        print(f"\n=== Window '{win.window_text()}' class={win.class_name()} ===")
        rows: list[dict] = []
        walk(win, 0, args.depth, types, rows)
        for r in rows:
            print(f"{'  ' * r['depth']}{r['control_type']}  name={r['name']!r}  id={r['auto_id']!r}  class={r['class_name']!r}")
        report["windows"].append({"title": win.window_text(), "class": win.class_name(), "elements": rows})

        if args.check_selectors:
            print("\n--- selector check (read-only) ---")
            for key, sel in DEFAULT_SELECTORS.items():
                if sel.class_name == "#32770" or key == "rack_window":
                    continue
                try:
                    matches = find_descendants(win, sel)
                    verdict = "OK" if len(matches) == 1 else f"{len(matches)} matches"
                except Exception as exc:  # noqa: BLE001
                    verdict = f"error {exc}"
                print(f"{key:28s} {verdict}")

    if args.json:
        args.json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
