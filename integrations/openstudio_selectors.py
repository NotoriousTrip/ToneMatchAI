"""UI Automation selectors for OpenStudio, stored per OpenStudio version.

What it is
----------
A selector describes how to find one control through Windows UI Automation
(UIA): its control type plus its accessible name and/or automation id.
OpenStudio's interface is React running inside WebView2, so UIA names come
from the HTML ``aria-label``/``title``/text of each element.

How it works
------------
``DEFAULT_SELECTORS`` were derived from OpenStudio's source code (file and
line noted per entry). They are *source-derived*, not yet confirmed on a
real Windows install. Running the connection wizard or
``scripts/inspect_openstudio.py`` confirms or overrides them, and the result
is saved to ``config/selectors-<openstudio version>.json``. When OpenStudio's
version changes, the stored file no longer matches and the app reports
"Calibration Required" until selectors are revalidated.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Selector:
    control_type: str | None = None
    title: str | None = None
    title_re: str | None = None
    auto_id: str | None = None
    class_name: str | None = None
    source: str = ""  # where in OpenStudio this came from

    def criteria(self) -> dict[str, Any]:
        """Keyword arguments for pywinauto ``child_window``/``descendants``."""
        out: dict[str, Any] = {}
        if self.control_type:
            out["control_type"] = self.control_type
        if self.title is not None:
            out["title"] = self.title
        if self.title_re is not None:
            out["title_re"] = self.title_re
        if self.auto_id is not None:
            out["auto_id"] = self.auto_id
        if self.class_name is not None:
            out["class_name"] = self.class_name
        return out

    def descendant_criteria(self) -> dict[str, Any]:
        """Keyword arguments accepted by pywinauto ``descendants()``.

        pywinauto 0.6.9 ``descendants()`` only builds UIA conditions from
        ``control_type``, ``title`` and ``class_name``; passing ``auto_id`` or
        ``title_re`` raises TypeError (seen on Windows, 2026-12-11). Those two
        are applied afterwards by :meth:`matches`.
        """
        return {k: v for k, v in self.criteria().items() if k in ("control_type", "title", "class_name")}

    def matches(self, element: Any) -> bool:
        """Python-side check for ``auto_id`` and ``title_re``."""
        import re

        if self.auto_id is not None and (element.element_info.automation_id or "") != self.auto_id:
            return False
        if self.title_re is not None and not re.match(self.title_re, element.window_text() or ""):
            return False
        return True


def find_descendants(parent: Any, selector: Selector) -> list[Any]:
    """All descendants of ``parent`` matching ``selector`` (pywinauto uia backend)."""
    return [e for e in parent.descendants(**selector.descendant_criteria()) if selector.matches(e)]


DEFAULT_SELECTORS: dict[str, Selector] = {
    # Top-level windows -------------------------------------------------
    # Built-in editor windows are titled with the FX name (FXChainPanel.tsx
    # handleOpenBuiltInEditor -> Main.cpp getPluginEditorTitleFromSession).
    "rack_window": Selector(title_re=r".*NAM Rack.*", source="FXChainPanel.tsx:864, Main.cpp:2267"),
    # Native Win32 file dialogs (JUCE FileChooser with native dialog = true).
    "import_file_dialog": Selector(
        class_name="#32770", title="Import NAM Rack Preset",
        source="NAMRackPanel.tsx:5130 showOpenDialog title",
    ),
    "export_file_dialog": Selector(
        class_name="#32770", title="Export NAM Rack Preset",
        source="NAMRackPanel.tsx:5020 showSaveDialog title",
    ),
    # Standard Windows common item dialog controls.
    "file_dialog_filename": Selector(control_type="Edit", auto_id="1148", source="Windows common file dialog"),
    # Save dialogs use a different id for the file-name box (seen on Windows 11, 2026-12-11).
    "file_dialog_filename_save": Selector(control_type="Edit", auto_id="1001", source="Windows common Save dialog"),
    "file_dialog_ok": Selector(control_type="Button", auto_id="1", source="Windows common file dialog"),
    # Inside the NAM Rack window (WebView2) -----------------------------
    # Seen on OpenStudio 0.1.09 (Windows, 2026-12-11): the rack header has a
    # Button class 'preset-title' named "Open preset library. Current preset: <name>".
    # It both opens the library and carries the active preset name. The older
    # source-derived "Open preset manager" button / preset ComboBox do not exist.
    "open_preset_manager": Selector(
        control_type="Button", title_re=r"^Open preset library\b.*", class_name="preset-title",
        source="OpenStudio 0.1.09 UIA inspection",
    ),
    "active_preset_combo": Selector(
        control_type="Button", title_re=r"^Open preset library\. Current preset: .*", class_name="preset-title",
        source="OpenStudio 0.1.09 UIA inspection",
    ),
    "library_import": Selector(control_type="Button", title="Import", source="NAMPresetManagerModal.tsx:256"),
    "library_export_current": Selector(
        control_type="Button", title="Export Current", source="NAMPresetManagerModal.tsx:262"
    ),
    # class_name keeps this from matching the file dialog's own Cancel, which
    # UIA lists inside the rack window on 0.1.09.
    "library_cancel": Selector(
        control_type="Button", title="Cancel", class_name="nam-preset-secondary",
        source="NAMPresetManagerModal.tsx:225; class seen on 0.1.09",
    ),
    "library_title": Selector(title="Preset Library", source="NAMPresetManagerModal.tsx:213 Modal title"),
    # Name prompts: <input aria-label={prompt.title}>, Enter confirms (NAMRackPanel.tsx:7424).
    "import_name_prompt": Selector(control_type="Edit", title="Import preset", source="NAMRackPanel.tsx:5150"),
    "export_name_prompt": Selector(
        control_type="Edit", title="Export current rack", source="NAMRackPanel.tsx:5050"
    ),
    # Rack page tabs (PEDALS / AMP / CAB / EQ / POST), class 'nav-item' on 0.1.09.
    "rack_nav_eq": Selector(
        control_type="Button", title="EQ", class_name="nav-item", source="OpenStudio 0.1.09 UIA inspection"
    ),
    # Shown instead of the EQ controls when no amp capture is loaded (0.1.09).
    "eq_requires_amp": Selector(
        control_type="Button", class_name="nam-amp-required-callout", source="OpenStudio 0.1.09 UIA inspection"
    ),
    # Missing-asset recovery card buttons (docs/nam-rack.md state contract).
    "missing_asset_locate": Selector(control_type="Button", title_re=r"^Locate\b.*", source="docs/nam-rack.md:1080"),
    # Main window transport (TransportBar.tsx:280-291).
    "transport_play": Selector(control_type="Button", title="Play", source="TransportBar.tsx:291"),
    "transport_cancel_prep": Selector(
        control_type="Button", title="Cancel recording preparation", source="TransportBar.tsx:280"
    ),
}

# Text OpenStudio shows in the Preset Library status line (role=status).
STATUS_SUCCESS_PREFIXES = {"import": "Imported ", "export": "Exported "}
STATUS_FAILURE_PATTERNS = (
    "Preset file is empty",
    "Preset file is not a NAM Rack bundle",
    "already exists. Choose a unique name",
    "could not be",
    "did not restore",
    "Import canceled",
    "Export canceled",
    "was canceled without making changes",
    "Preset data could not be imported",
)


@dataclass
class SelectorStore:
    """Selectors for one OpenStudio version, with calibration flags."""

    openstudio_version: str
    selectors: dict[str, Selector] = field(default_factory=lambda: dict(DEFAULT_SELECTORS))
    confirmed: dict[str, bool] = field(default_factory=dict)

    @staticmethod
    def file_for(config_dir: Path, version: str) -> Path:
        safe = "".join(c if c.isalnum() or c in ".-_" else "_" for c in version) or "unknown"
        return config_dir / f"selectors-{safe}.json"

    @classmethod
    def load(cls, config_dir: Path, version: str) -> "SelectorStore":
        path = cls.file_for(config_dir, version)
        store = cls(version)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            for key, raw in data.get("selectors", {}).items():
                store.selectors[key] = Selector(**raw)
            store.confirmed = {k: bool(v) for k, v in data.get("confirmed", {}).items()}
        return store

    def save(self, config_dir: Path) -> Path:
        config_dir.mkdir(parents=True, exist_ok=True)
        path = self.file_for(config_dir, self.openstudio_version)
        payload = {
            "openstudio_version": self.openstudio_version,
            "selectors": {k: asdict(v) for k, v in self.selectors.items()},
            "confirmed": self.confirmed,
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    @property
    def is_calibrated(self) -> bool:
        required = ("rack_window", "open_preset_manager", "library_import", "import_file_dialog")
        return all(self.confirmed.get(k) for k in required)

    def get(self, key: str) -> Selector:
        return self.selectors[key]
