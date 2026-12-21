"""Automatic import of a NAM Rack preset into a running OpenStudio (Windows).

What it is
----------
The bridge drives OpenStudio's *own* Preset Library Import, the same thing
a person would click, through Windows UI Automation. OpenStudio is not
modified, recompiled or sent undocumented commands.

How it works (one Apply)
------------------------
1. **Preflight** - OpenStudio is installed and running; exactly one NAM
   Rack window is open; the user has confirmed it is the intended (bass)
   rack; no unknown native dialog is open; the transport is not
   recording/playing (or the user explicitly confirmed it is safe).
2. **Validate** the chosen ``.ospreset`` (either form) and check that its
   NAM capture / cabinet IR files exist.
3. **Back up** the current tone with OpenStudio's *Export Current* into
   ``%LOCALAPPDATA%\\ToneMatchAI\\backups``; the export is re-read and
   validated. If that fails the apply stops, unless the user explicitly
   allowed continuing without a rollback.
4. **Stage** an import bundle with a unique preset name in
   ``%LOCALAPPDATA%\\ToneMatchAI\\staging`` (never overwrites anything).
5. **Import** - Open preset manager -> Import -> type the staged path into
   the Windows file dialog -> confirm the prefilled name with Enter.
6. **Verify** - Preset Library status reads ``Imported <name>``, the rack's
   current-preset box shows ``<name>``, and OpenStudio's preset library on
   disk contains the preset with a sidecar pointing at the staged file.
   Only when the UI *and* disk checks pass is the result "Preset Applied";
   partial evidence gives "Verification Required".
7. Close the Preset Library and hand focus back to ToneMatch AI.

Any unexpected state stops the sequence: no further clicks are sent. Every
step has a timeout. Applies are serialized by a lock.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol

from core.app_paths import AppPaths, sanitize_preset_name
from core.restore_history import RestoreEntry, RestoreHistory
from integrations.openstudio_preset import (
    PresetFormatError,
    build_import_bundle,
    load_preset,
    save_import_bundle,
)
from integrations.openstudio_selectors import (
    STATUS_FAILURE_PATTERNS,
    STATUS_SUCCESS_PREFIXES,
    SelectorStore,
    find_descendants,
)
from integrations.openstudio_validator import (
    LibraryVerification,
    SliderReading,
    ValueCheck,
    candidate_library_dirs,
    compare_stored_values,
    compare_ui_values,
    library_names,
    other_property_differences,
    verify_library_import,
)

log = logging.getLogger("tonematch.bridge")

INNO_APP_ID = "{B8E63C80-6F66-4C32-AF3B-6AA9D9A2F5B6}"  # packaging/windows/OpenStudio.iss
EXE_NAME = "OpenStudio.exe"
MSIX_PREFIX = "SouravDas.OpenStudio_"


class ConnectionStatus(str, Enum):
    CONNECTED = "Connected"
    DISCONNECTED = "Disconnected"
    CONNECTING = "Connecting"
    CALIBRATION_REQUIRED = "Calibration Required"
    APPLYING = "Applying Preset"
    APPLIED = "Preset Applied"
    VERIFICATION_REQUIRED = "Verification Required"
    ERROR = "Error"


class ErrorCode(str, Enum):
    NOT_WINDOWS = "not_windows"
    NOT_INSTALLED = "openstudio_not_installed"
    NOT_RUNNING = "openstudio_not_running"
    NO_RACK = "nam_rack_not_open"
    MULTIPLE_RACKS = "multiple_nam_racks"
    TARGET_UNCONFIRMED = "target_rack_unconfirmed"
    ACTIVE_TRANSPORT = "active_recording_or_playback"
    TRANSPORT_UNKNOWN = "transport_state_unknown"
    UNKNOWN_DIALOG = "unknown_dialog_open"
    INVALID_PRESET = "invalid_preset"
    UNSUPPORTED_VERSION = "unsupported_preset_version"
    MISSING_ASSET = "missing_capture_or_ir"
    BACKUP_FAILED = "backup_failed"
    UI_AUTOMATION = "ui_automation_failure"
    IMPORT_FAILED = "import_failed"
    VERIFICATION_FAILED = "verification_failed"
    ROLLBACK_FAILED = "rollback_failed"
    BUSY = "operation_in_progress"
    CALIBRATION = "calibration_required"


class BridgeError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------- discovery
@dataclass
class InstallInfo:
    installed: bool
    exe_path: Path | None = None
    version: str | None = None
    kind: str = "unknown"  # installer | msix | running-only | unknown
    msix_family: str | None = None


@dataclass
class ProcessInfo:
    pid: int
    exe_path: Path | None
    version: str | None


class OpenStudioLocator:
    """Finds OpenStudio on disk and in the process list."""

    def detect_installation(self) -> InstallInfo:
        if sys.platform != "win32":
            return InstallInfo(False)
        info = self._from_registry()
        if info:
            return info
        default = Path(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\Program Files"))) / "OpenStudio" / EXE_NAME
        if default.is_file():
            return InstallInfo(True, default, file_version(default), "installer")
        family = self._msix_family()
        if family:
            return InstallInfo(True, None, None, "msix", family)
        running = self.find_running()
        if running:
            return InstallInfo(True, running.exe_path, running.version, "running-only")
        return InstallInfo(False)

    def _from_registry(self) -> InstallInfo | None:
        import winreg  # stdlib, Windows only

        sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{INNO_APP_ID}_is1"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | view) as key:
                        location = winreg.QueryValueEx(key, "InstallLocation")[0]
                        try:
                            version = winreg.QueryValueEx(key, "DisplayVersion")[0]
                        except OSError:
                            version = None
                        exe = Path(location) / EXE_NAME
                        if exe.is_file():
                            return InstallInfo(True, exe, version or file_version(exe), "installer")
                except OSError:
                    continue
        return None

    @staticmethod
    def _msix_family() -> str | None:
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return None
        packages = Path(local) / "Packages"
        if packages.is_dir():
            for entry in packages.iterdir():
                if entry.name.startswith(MSIX_PREFIX):
                    return entry.name
        return None

    def find_running(self) -> ProcessInfo | None:
        import psutil

        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                if (proc.info.get("name") or "").lower() == EXE_NAME.lower():
                    exe = Path(proc.info["exe"]) if proc.info.get("exe") else None
                    return ProcessInfo(proc.info["pid"], exe, file_version(exe) if exe else None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    def launch(self, install: InstallInfo) -> None:
        if install.exe_path and install.kind in ("installer", "running-only"):
            subprocess.Popen([str(install.exe_path)], close_fds=True)  # noqa: S603
        elif install.kind == "msix" and install.msix_family:
            # Application Id "OpenStudio" from packaging/msix/AppxManifest.xml.in
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{install.msix_family}!OpenStudio"])  # noqa: S603,S607
        else:
            raise BridgeError(ErrorCode.NOT_INSTALLED, "OpenStudio could not be found to launch.")


def file_version(path: Path | None) -> str | None:
    if not path or sys.platform != "win32":
        return None
    try:
        import win32api  # pywin32

        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:  # noqa: BLE001 - version is informational
        return None


# --------------------------------------------------------------- UI driver
class UiDriver(Protocol):
    """Everything the workflow needs from the UI. Real: :class:`PywinautoDriver`."""

    def rack_windows(self, pid: int) -> list[object]: ...
    def unexpected_dialogs(self, pid: int, allowed_titles: set[str]) -> list[str]: ...
    def transport_state(self, pid: int) -> str: ...  # "idle" | "active" | "unknown"
    def read_active_preset(self, rack: object) -> tuple[str, bool] | None: ...
    def open_preset_library(self, rack: object, timeout: float) -> None: ...
    def click_library_button(self, rack: object, key: str, timeout: float) -> None: ...
    def submit_file_dialog(self, pid: int, dialog_key: str, path: Path, timeout: float) -> None: ...
    def confirm_name_prompt(self, rack: object, prompt_key: str, name: str, timeout: float) -> None: ...
    def wait_library_status(self, rack: object, action: str, name: str, timeout: float) -> tuple[bool, str]: ...
    def missing_asset_prompt_visible(self, rack: object) -> bool: ...
    def close_preset_library(self, rack: object, timeout: float) -> None: ...


class PywinautoDriver:
    """UI Automation implementation (pywinauto, ``uia`` backend).

    Elements are activated through UIA patterns (Invoke/Value), not by
    clicking screen coordinates. Keyboard input is used only for Enter in a
    name prompt (OpenStudio handles Enter there, NAMRackPanel.tsx:7424) and
    as a fallback when a WebView2 text box ignores ValuePattern.
    """

    def __init__(self, selectors: SelectorStore) -> None:
        if sys.platform != "win32":
            raise BridgeError(ErrorCode.NOT_WINDOWS, "UI automation needs Windows.")
        from pywinauto import Desktop  # imported lazily so tests run anywhere

        self._desktop = Desktop(backend="uia")
        self.sel = selectors

    # -- helpers
    def _top(self, pid: int) -> list[object]:
        return list(self._desktop.windows(process=pid, visible_only=True))

    def _find(self, parent, key: str, timeout: float):
        # Rack windows come from Desktop.windows() as UIAWrapper objects, which
        # have no child_window() (seen on Windows, 2026-12-11), so poll
        # descendants instead; works for wrappers and WindowSpecifications.
        selector = self.sel.get(key)
        spec = selector.criteria()
        deadline = time.monotonic() + timeout
        last_exc: Exception | None = None
        while True:
            try:
                for ctrl in find_descendants(parent, selector):
                    if ctrl.is_visible():
                        return ctrl
            except Exception as exc:  # noqa: BLE001 - pywinauto raises several types
                last_exc = exc
            if time.monotonic() >= deadline:
                raise BridgeError(
                    ErrorCode.UI_AUTOMATION, f"Could not find '{key}' ({spec}) within {timeout:.0f}s"
                ) from last_exc
            time.sleep(0.2)

    @staticmethod
    def _activate(ctrl) -> None:
        """Press a control through UIA patterns, never by mouse coordinates.

        OpenStudio 0.1.09 (WebView2) exposes some buttons without the Invoke
        pattern: the rack's "Open preset library" button has only
        ExpandCollapse + LegacyIAccessible (seen on Windows, 2026-12-11).
        """
        el = ctrl.element_info.element
        if el.GetCurrentPropertyValue(30031):  # IsInvokePatternAvailable
            ctrl.invoke()
        elif el.GetCurrentPropertyValue(30028):  # IsExpandCollapsePatternAvailable
            ctrl.expand()
        elif el.GetCurrentPropertyValue(30090):  # IsLegacyIAccessiblePatternAvailable
            from pywinauto import uia_defines

            uia_defines.get_elem_interface(el, "LegacyIAccessible").DoDefaultAction()
        else:
            raise BridgeError(ErrorCode.UI_AUTOMATION, f"'{ctrl.window_text()}' cannot be pressed via UI Automation")

    def _all(self, parent, key: str) -> list[object]:
        try:
            return find_descendants(parent, self.sel.get(key))
        except Exception:  # noqa: BLE001
            return []

    def _exists(self, parent, key: str) -> object | None:
        matches = self._all(parent, key)
        return matches[0] if matches else None

    def _dialogs(self, pid: int) -> list[object]:
        """Native #32770 dialogs of OpenStudio, top-level *or owned*.

        On Windows (OpenStudio 0.1.09) the Import file dialog shows up in UIA
        as a child Window of the NAM Rack window, not as a top-level window.
        """
        out = []
        for w in self._top(pid):
            if w.class_name() == "#32770":
                out.append(w)
                continue
            try:
                out.extend(c for c in w.descendants(control_type="Window") if c.class_name() == "#32770")
            except Exception:  # noqa: BLE001
                pass
        return out

    def _wait_dialog(self, pid: int, dialog_key: str, timeout: float):
        title = self.sel.get(dialog_key).title
        deadline = time.monotonic() + timeout
        while True:
            for d in self._dialogs(pid):
                if d.window_text() == title:
                    return d
            if time.monotonic() >= deadline:
                raise BridgeError(ErrorCode.UI_AUTOMATION, f"'{title}' file dialog did not appear")
            time.sleep(0.2)

    def _dialog_open(self, pid: int, handle: int) -> bool:
        return any(d.handle == handle for d in self._dialogs(pid))

    # -- protocol
    def rack_windows(self, pid: int) -> list[object]:
        pattern = re.compile(self.sel.get("rack_window").title_re or ".*NAM Rack.*")
        return [w for w in self._top(pid) if pattern.match(w.window_text() or "") and w.class_name() != "#32770"]

    def unexpected_dialogs(self, pid: int, allowed_titles: set[str]) -> list[str]:
        return [
            d.window_text() or "(untitled dialog)"
            for d in self._dialogs(pid)
            if d.window_text() not in allowed_titles
        ]

    def transport_state(self, pid: int) -> str:
        rack_titles = {w.window_text() for w in self.rack_windows(pid)}
        for win in self._top(pid):
            if win.class_name() == "#32770" or win.window_text() in rack_titles:
                continue
            if self._exists(win, "transport_cancel_prep"):
                return "active"
            # OpenStudio 0.1.09 shows two Play buttons (toolbar + transport bar).
            plays = self._all(win, "transport_play")
            if plays:
                # Play is disabled while playing/recording (TransportBar.tsx:286).
                return "idle" if all(p.is_enabled() for p in plays) else "active"
        return "unknown"

    def read_active_preset(self, rack) -> tuple[str, bool] | None:
        # OpenStudio 0.1.09: with the Preset Library open, the loaded preset is
        # the Text right after "CURRENT PRESET". The rack header button keeps a
        # different label ("Start a New Rig") after an import, so it is only a
        # fallback when the library is closed (seen on Windows, 2026-12-11).
        texts = self._status_texts(rack)
        if "CURRENT PRESET" in texts:
            i = texts.index("CURRENT PRESET")
            if i + 1 < len(texts) and texts[i + 1].strip():
                text = texts[i + 1].strip()
                dirty = text.endswith(" *")
                return (text[:-2].strip() if dirty else text), dirty
        combo = self._exists(rack, "active_preset_combo")
        if combo is None:
            return None
        text = ""
        for getter in (
            lambda: combo.iface_value.CurrentValue,
            lambda: combo.selected_text(),
            lambda: combo.window_text(),
        ):
            try:
                text = (getter() or "").strip()
            except Exception:  # noqa: BLE001
                text = ""
            if text and text != "Current Preset or Template for Current Capture":
                break
        # OpenStudio 0.1.09: "Open preset library. Current preset: <name>" on a Button.
        prefix = "Open preset library. Current preset: "
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
        if not text:
            return None
        dirty = text.endswith(" *")
        return (text[:-2].strip() if dirty else text), dirty

    def open_preset_library(self, rack, timeout: float) -> None:
        if self._exists(rack, "library_import") is None:
            self._activate(self._find(rack, "open_preset_manager", timeout))
        self._find(rack, "library_import", timeout)

    def click_library_button(self, rack, key: str, timeout: float) -> None:
        button = self._find(rack, key, timeout)
        if not button.is_enabled():
            raise BridgeError(ErrorCode.UI_AUTOMATION, f"'{key}' is disabled (Preset Library busy?)")
        self._activate(button)

    def submit_file_dialog(self, pid: int, dialog_key: str, path: Path, timeout: float) -> None:
        dlg = self._wait_dialog(pid, dialog_key, timeout)
        handle = dlg.handle
        # Open dialogs: Edit id 1148; Save dialogs: Edit id 1001.
        box_deadline = time.monotonic() + timeout
        while True:
            boxes = self._all(dlg, "file_dialog_filename") or self._all(dlg, "file_dialog_filename_save")
            if boxes:
                name_box = boxes[0]
                break
            if time.monotonic() >= box_deadline:
                raise BridgeError(ErrorCode.UI_AUTOMATION, "File dialog has no file-name box (ids 1148/1001)")
            time.sleep(0.2)
        # ValuePattern (set_edit_text) changes the box's text but the common
        # dialog does not commit it: on Windows 11 the Save dialog then saved
        # under the prefilled name in its current folder (seen 2026-12-11).
        # Typing the whole path as keystrokes was committed reliably, but on
        # 2026-12-11 another window took the focus mid-typing: only
        # 'C:\Users\lui' reached the box and the rest went elsewhere. So the
        # text is now put in with WM_SETTEXT (no keystrokes), and only a
        # "space, backspace" is typed to commit it - and only while the dialog
        # really has the keyboard focus.
        from pywinauto.controls.win32_controls import EditWrapper

        # The dialog can still be initialising and clear the box right after
        # we fill it (seen 2026-12-11: the box was empty afterwards), so let it
        # settle first and retry a few times.
        time.sleep(0.5)
        for _attempt in range(4):
            if _attempt:
                time.sleep(0.7)
                # The box may have been re-created while the dialog loaded: find it again.
                boxes = self._all(dlg, "file_dialog_filename") or self._all(dlg, "file_dialog_filename_save")
                if boxes:
                    name_box = boxes[0]
            EditWrapper(name_box.handle).set_edit_text(str(path))
            if not self._value_settles(name_box, str(path), normcase=True):
                continue
            # {END} first: focusing the box selects its text, and a space would replace it.
            self._type_if_foreground(dlg, name_box, "{END} {BACKSPACE}")
            time.sleep(0.3)
            if self._value_settles(name_box, str(path), normcase=True):
                break
        else:
            try:
                shown = name_box.get_value()
            except Exception:  # noqa: BLE001
                shown = "(unreadable)"
            raise BridgeError(ErrorCode.UI_AUTOMATION,
                              f"File dialog did not accept the preset path (the box shows {shown!r})")
        self._activate(self._find(dlg, "file_dialog_ok", timeout))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._dialog_open(pid, handle):
                return
            # Windows reports bad paths etc. in a message box owned by the file
            # dialog (e.g. "Path does not exist."). Report it; never dismiss it.
            for d in self._dialogs(pid):
                if d.handle != handle and d.window_text() == dlg.window_text():
                    try:
                        msg = " ".join(t.window_text() for t in d.descendants(control_type="Text") if t.window_text())
                    except Exception:  # noqa: BLE001
                        msg = "(unreadable message)"
                    raise BridgeError(
                        ErrorCode.UI_AUTOMATION,
                        f"Windows refused the file path: {msg.strip()} The dialog is still open; please close it.",
                    )
            time.sleep(0.2)
        raise BridgeError(ErrorCode.UI_AUTOMATION, "File dialog stayed open (unexpected prompt inside it?)")

    def confirm_name_prompt(self, rack, prompt_key: str, name: str, timeout: float) -> None:
        edit = self._find(rack, prompt_key, timeout)
        current = (edit.get_value() or "").strip()
        if current != name:
            # The WebView2 (React) input updates its value a moment after the
            # keystrokes, so wait for it to settle before judging (seen on
            # Windows, 2026-12-11: an immediate read gave a false failure).
            try:
                edit.set_edit_text(name)
            except Exception:  # noqa: BLE001
                pass
            if not self._value_settles(edit, name):
                escaped = re.sub(r"([+^%~(){}\[\]])", r"{\1}", name)
                self._type_if_foreground(rack, edit, "^a{BACKSPACE}" + escaped)
            if not self._value_settles(edit, name):
                raise BridgeError(ErrorCode.UI_AUTOMATION, "Name prompt does not show the expected preset name")
        self._type_if_foreground(rack, edit, "{ENTER}")

    @staticmethod
    def _type_if_foreground(window, ctrl, keys: str, timeout: float = 3.0) -> None:
        """Send ``keys`` to ``ctrl`` only while ``window`` is the foreground window.

        Keystrokes go to whatever window has the focus, so they are never sent
        while the user (or another program) has taken it.
        """
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetForegroundWindow.restype = ctypes.c_void_p

        def in_front() -> bool:
            fg = user32.GetForegroundWindow()
            return bool(fg) and (fg == window.handle or user32.GetAncestor(ctypes.c_void_p(fg), 2) == window.handle)

        deadline = time.monotonic() + timeout
        while not in_front():
            try:
                window.set_focus()
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() >= deadline:
                raise BridgeError(
                    ErrorCode.UI_AUTOMATION,
                    "Another window has the keyboard focus, so ToneMatch AI did not type into OpenStudio's dialog. "
                    "Please don't use the keyboard or mouse while a tone is being applied, then try again.",
                )
            time.sleep(0.2)
        ctrl.set_focus()
        if not in_front():
            raise BridgeError(ErrorCode.UI_AUTOMATION, "Lost the keyboard focus before typing; nothing was typed.")
        ctrl.type_keys(keys, with_spaces=True, set_foreground=False)

    @staticmethod
    def _value_settles(edit, expected: str, *, normcase: bool = False, timeout: float = 3.0) -> bool:
        norm = os.path.normcase if normcase else (lambda s: s)
        deadline = time.monotonic() + timeout
        while True:
            try:
                if norm((edit.get_value() or "").strip()) == norm(expected):
                    return True
            except Exception:  # noqa: BLE001
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def _status_texts(self, rack) -> list[str]:
        try:
            return [t.window_text() for t in rack.descendants(control_type="Text") if t.window_text()]
        except Exception:  # noqa: BLE001
            return []

    def wait_library_status(self, rack, action: str, name: str, timeout: float) -> tuple[bool, str]:
        success = f"{STATUS_SUCCESS_PREFIXES[action]}{name}"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for text in self._status_texts(rack):
                if text.strip().casefold() == success.casefold():
                    return True, text
                if any(p.casefold() in text.casefold() for p in STATUS_FAILURE_PATTERNS):
                    return False, text
            time.sleep(0.25)
        return False, f"No result from OpenStudio within {timeout:.0f}s"

    def missing_asset_prompt_visible(self, rack) -> bool:
        return self._exists(rack, "missing_asset_locate") is not None

    def close_preset_library(self, rack, timeout: float) -> None:
        if self._exists(rack, "library_import") is None:
            return
        self.click_library_button(rack, "library_cancel", timeout)

    def read_eq_controls(self, rack, timeout: float) -> list[SliderReading]:
        """Show the rack's EQ page and read every slider's RangeValue.

        Switching the rack page only changes what the editor shows, not the
        tone. Sliders expose RangeValue on OpenStudio 0.1.09 (seen on the
        main page, 2026-12-11).
        """
        # The library modal closes a moment after Cancel (seen on 0.1.09, 2026-12-11).
        closing_deadline = time.monotonic() + timeout
        while self._exists(rack, "library_import") is not None:
            if time.monotonic() >= closing_deadline:
                raise BridgeError(ErrorCode.UI_AUTOMATION, "Preset Library is still open; EQ page not readable")
            time.sleep(0.25)
        nav = self._exists(rack, "rack_nav_eq")
        if nav is not None:
            self._activate(nav)
            time.sleep(0.6)  # React re-render
        callout = self._exists(rack, "eq_requires_amp")
        if callout is not None:
            # Seen on 0.1.09 (2026-12-11): with no amp capture loaded the EQ page
            # shows only this callout and no EQ sliders.
            raise BridgeError(
                ErrorCode.UI_AUTOMATION,
                f"OpenStudio shows '{callout.window_text()}', so the EQ sliders are hidden and cannot be read",
            )
        out: list[SliderReading] = []
        deadline = time.monotonic() + timeout
        while True:
            try:
                for s in rack.descendants(control_type="Slider"):
                    rv = s.iface_range_value
                    out.append(SliderReading(
                        s.window_text() or "", float(rv.CurrentValue), float(rv.CurrentMinimum), float(rv.CurrentMaximum)
                    ))
                # The EQ on/off switch is a Button "EQ Power: On|Off" (0.1.09, 2026-12-11).
                for b in rack.descendants(control_type="Button"):
                    m = re.match(r"^EQ Power:\s*(On|Off)\b", b.window_text() or "", re.IGNORECASE)
                    if m:
                        out.append(SliderReading("EQ Power", 1.0 if m.group(1).lower() == "on" else 0.0, 0.0, 1.0))
            except Exception:  # noqa: BLE001
                out = []
            if out or time.monotonic() >= deadline:
                return out
            time.sleep(0.25)

    def cancel_file_dialog(self, pid: int, dialog_key: str, timeout: float) -> bool:
        """Cancel *our own* file dialog (Windows Cancel button has id 2)."""
        try:
            dlg = self._wait_dialog(pid, dialog_key, timeout)
            handle = dlg.handle
            cancel = [b for b in dlg.descendants(control_type="Button") if b.element_info.automation_id == "2"]
            if not cancel:
                return False
            try:
                dlg.set_focus()  # Invoke was ignored while the dialog lacked focus (seen 2026-12-11)
            except Exception:  # noqa: BLE001
                pass
            self._activate(cancel[0])
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not self._dialog_open(pid, handle):
                    return True
                time.sleep(0.2)
            return False
        except Exception:  # noqa: BLE001
            return False


# --------------------------------------------------------------- workflow
@dataclass
class ApplyOptions:
    target_confirmed_by_user: bool = False   # user confirmed the open rack is the bass rack
    transport_confirmed_safe: bool = False   # user confirmed nothing is recording (when UIA can't tell)
    allow_without_backup: bool = False
    read_eq_from_ui: bool = False            # switch the rack to its EQ page after Apply and read the sliders
    step_timeout_s: float = 15.0
    import_timeout_s: float = 45.0


@dataclass
class ApplyResult:
    status: ConnectionStatus
    message: str
    preset_name: str | None = None
    staged_file: Path | None = None
    backup_file: Path | None = None
    error_code: ErrorCode | None = None
    warnings: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    verification: LibraryVerification | None = None
    library_checks: list[ValueCheck] = field(default_factory=list)  # requested vs OpenStudio's stored file
    ui_checks: list[ValueCheck] = field(default_factory=list)       # requested vs rack sliders (UIA)
    ui_sliders: list[SliderReading] = field(default_factory=list)   # everything UIA showed on the EQ page
    other_differences: list[str] = field(default_factory=list)      # non-EQ fields OpenStudio stored differently
    previous_preset: str | None = None      # rack preset name before this Apply
    restored_entry: "RestoreEntry | None" = None


@dataclass
class ConnectionReport:
    status: ConnectionStatus
    message: str
    install: InstallInfo | None = None
    process: ProcessInfo | None = None
    rack_count: int = 0
    transport: str = "unknown"
    calibrated: bool = False


class OpenStudioBridge:
    def __init__(
        self,
        paths: AppPaths,
        *,
        locator: OpenStudioLocator | None = None,
        driver_factory: Callable[[SelectorStore], UiDriver] | None = None,
        library_dirs: list[Path] | None = None,
        on_status: Callable[[ConnectionStatus, str], None] | None = None,
    ) -> None:
        self.paths = paths.ensure()
        self.locator = locator or OpenStudioLocator()
        self._driver_factory = driver_factory or PywinautoDriver
        self._library_dirs = library_dirs
        self._on_status = on_status or (lambda s, m: None)
        self._lock = threading.Lock()
        self.last_backup: Path | None = None
        self.history = RestoreHistory(self.paths.config / "restore_history.json", validator=load_preset)

    # ---------------------------------------------------- helpers
    def library_dirs(self) -> list[Path]:
        return self._library_dirs if self._library_dirs is not None else candidate_library_dirs()

    def _emit(self, status: ConnectionStatus, msg: str) -> None:
        log.info(msg, extra={"data": {"status": status.value}})
        self._on_status(status, msg)

    def _selectors(self, version: str | None) -> SelectorStore:
        return SelectorStore.load(self.paths.config, version or "unknown")

    # ---------------------------------------------------- connection
    def check_connection(self) -> ConnectionReport:
        if sys.platform != "win32" and self._driver_factory is PywinautoDriver:
            return ConnectionReport(ConnectionStatus.ERROR, "ToneMatch AI's OpenStudio bridge runs on Windows only.")
        install = self.locator.detect_installation()
        proc = self.locator.find_running()
        if not proc:
            msg = "OpenStudio is not running." if install.installed else "OpenStudio is not installed."
            return ConnectionReport(ConnectionStatus.DISCONNECTED, msg, install)
        selectors = self._selectors(proc.version)
        driver = self._driver_factory(selectors)
        racks = driver.rack_windows(proc.pid)
        transport = driver.transport_state(proc.pid)
        report = ConnectionReport(
            ConnectionStatus.CONNECTED, "", install, proc, len(racks), transport, selectors.is_calibrated
        )
        if not selectors.is_calibrated:
            report.status = ConnectionStatus.CALIBRATION_REQUIRED
            report.message = (
                f"Run the connection wizard for OpenStudio {proc.version or '(unknown version)'} "
                "to confirm the NAM Rack controls."
            )
        elif len(racks) == 0:
            report.message = "Connected. Open the NAM Rack on your bass track."
        elif len(racks) > 1:
            report.message = f"Connected, but {len(racks)} NAM Rack windows are open. Close all but the bass rack."
        else:
            report.message = "Connected. One NAM Rack window is open."
        return report

    # ---------------------------------------------------- public ops
    def apply_preset(
        self,
        source: Path,
        options: ApplyOptions,
        *,
        display_stem: str | None = None,
        expected_values: dict[str, float] | None = None,
    ) -> ApplyResult:
        """Import ``source``. ``expected_values`` (NAM Rack id -> value) are
        compared with OpenStudio's stored library file, and with the rack's
        EQ sliders when ``options.read_eq_from_ui`` is set."""
        if not self._lock.acquire(blocking=False):
            return ApplyResult(ConnectionStatus.ERROR, "Another apply is already running.", error_code=ErrorCode.BUSY)
        try:
            return self._run_apply(Path(source), options, display_stem, is_restore=False, expected=expected_values)
        finally:
            self._lock.release()

    def next_restore(self) -> tuple[RestoreEntry | None, list[str]]:
        """The tone the next Restore would return to (None if there is no valid backup)."""
        return self.history.peek()

    def restore_previous(self, options: ApplyOptions) -> ApplyResult:
        """Step back one Apply: re-import the newest valid backup, then drop it from the history."""
        entry, skipped = self.history.peek()
        if entry is None:
            msg = "No valid backup exists, so there is no earlier tone to restore."
            if skipped:
                msg += " " + " ".join(skipped)
            return ApplyResult(ConnectionStatus.ERROR, msg, error_code=ErrorCode.ROLLBACK_FAILED, warnings=skipped)
        if not self._lock.acquire(blocking=False):
            return ApplyResult(ConnectionStatus.ERROR, "Another apply is already running.", error_code=ErrorCode.BUSY)
        try:
            options = ApplyOptions(**{**options.__dict__, "allow_without_backup": True})
            result = self._run_apply(entry.path, options, "ToneMatch Restore", is_restore=True)
            result.warnings[:0] = skipped
            result.restored_entry = entry
            if result.status is ConnectionStatus.APPLIED:
                self.history.pop(entry)
                result.message = f"Restored {entry.describe()}. " + result.message
                nxt, _ = self.history.peek()
                result.steps.append("Next Restore would return to " + (nxt.describe() if nxt else "nothing (no older backup)"))
            else:
                result.error_code = result.error_code or ErrorCode.ROLLBACK_FAILED
            return result
        finally:
            self._lock.release()

    # ---------------------------------------------------- the sequence
    def _run_apply(
        self,
        source: Path,
        opt: ApplyOptions,
        display_stem: str | None,
        *,
        is_restore: bool,
        expected: dict[str, float] | None = None,
    ) -> ApplyResult:
        steps: list[str] = []
        result = ApplyResult(ConnectionStatus.APPLYING, "", steps=steps)
        self._emit(ConnectionStatus.APPLYING, "Restoring previous tone" if is_restore else "Applying preset")
        rack = None
        driver: UiDriver | None = None
        try:
            # 1. validate preset first (cheap, no UI)
            try:
                loaded = load_preset(source)
            except PresetFormatError as exc:
                raise BridgeError(ErrorCode.INVALID_PRESET, str(exc)) from exc
            result.warnings.extend(loaded.warnings)
            missing = [a for a in loaded.asset_references() if not a.exists]
            if missing:
                raise BridgeError(
                    ErrorCode.MISSING_ASSET,
                    "Missing files referenced by the preset: "
                    + "; ".join(f"{a.role} {a.path}" for a in missing),
                )
            steps.append(f"Validated preset ({loaded.form.value})")

            # 2. preflight
            proc, driver, rack = self._preflight(opt, steps)

            # 3. backup current tone (one backup per Apply; a Restore makes none)
            if not is_restore:
                try:
                    before = driver.read_active_preset(rack)
                    result.previous_preset = before[0] if before else None
                    result.backup_file = self._backup_current(proc.pid, driver, rack, opt)
                    self.last_backup = result.backup_file
                    steps.append(f"Backed up current tone to {result.backup_file.name}")
                except BridgeError as exc:
                    if not opt.allow_without_backup:
                        raise BridgeError(
                            ErrorCode.BACKUP_FAILED,
                            f"Could not back up the current tone ({exc.message}). Nothing was changed.",
                        ) from exc
                    result.warnings.append(f"No rollback available: {exc.message}")
                    steps.append("Backup failed; continuing because the user allowed it")
                self._assert_no_unknown_dialogs(proc.pid, driver)

            # 4. stage the import bundle under a unique name
            name = self._unique_library_name(display_stem or loaded.preset_name or "ToneMatch")
            staged = save_import_bundle(self.paths.staging, name, build_import_bundle(loaded, name))
            result.preset_name, result.staged_file = name, staged
            steps.append(f"Staged {staged.name} as preset '{name}'")
            if result.backup_file is not None:
                # Pushed before the import: if the import half-fails, the tone may
                # already have changed, and this backup is still the way back.
                self.history.push(result.backup_file, name, result.previous_preset)

            # 5. import through OpenStudio's own Preset Library
            ok, status_text = self._import(proc.pid, driver, rack, staged, name, opt)
            steps.append(f"OpenStudio status: {status_text}")
            if not ok:
                raise BridgeError(ErrorCode.IMPORT_FAILED, f"OpenStudio reported: {status_text}")

            # 6. verify
            active = driver.read_active_preset(rack)
            verification = verify_library_import(name, staged, self.library_dirs(), loaded.tree)
            result.verification = verification
            ui_ok = active is not None and active[0].casefold() == name.casefold() and not active[1]
            steps.append(f"Rack shows active preset: {active!r}")
            if driver.missing_asset_prompt_visible(rack):
                result.warnings.append("OpenStudio is showing a missing capture/IR recovery card.")
                ui_ok = False
            library_closed = True
            try:
                driver.close_preset_library(rack, opt.step_timeout_s)
            except BridgeError as exc:
                library_closed = False
                result.warnings.append(f"Preset Library left open: {exc.message}")

            values_ok = True
            if expected and verification.stored_tree is not None:
                result.library_checks = compare_stored_values(expected, verification.stored_tree)
                steps += [f"Library file: {c}" for c in result.library_checks]
                values_ok = all(c.ok for c in result.library_checks)
                if loaded.tree is not None:
                    result.other_differences = other_property_differences(
                        loaded.tree, verification.stored_tree, set(expected)
                    )
                    if result.other_differences:
                        result.warnings.append(
                            f"OpenStudio stored {len(result.other_differences)} non-EQ field(s) differently "
                            "from the generated preset (normally its own canonicalisation): "
                            + "; ".join(result.other_differences[:8])
                        )
            elif expected:
                values_ok = False
                steps.append("Library file: could not be read, EQ values not verified")

            if expected and opt.read_eq_from_ui:
                reader = getattr(driver, "read_eq_controls", None)
                if reader is None or not library_closed:
                    steps.append("Rack UI: EQ sliders not read (reader unavailable or Preset Library still open)")
                else:
                    try:
                        result.ui_sliders = reader(rack, opt.step_timeout_s)
                        result.ui_checks = compare_ui_values(expected, result.ui_sliders)
                        steps.append(
                            "Rack UI sliders seen: "
                            + (", ".join(f"{s.name!r}={s.value:g}" for s in result.ui_sliders) or "none")
                        )
                        steps += [f"Rack UI: {c}" for c in result.ui_checks]
                        if any(c.readable and not c.ok for c in result.ui_checks):
                            values_ok = False
                    except BridgeError as exc:
                        result.warnings.append(f"Rack EQ sliders could not be read: {exc.message}")

            if ui_ok and verification.ok and values_ok:
                result.status = ConnectionStatus.APPLIED
                result.message = f"'{name}' is loaded in the NAM Rack (verified in the UI and in OpenStudio's library)."
            else:
                result.status = ConnectionStatus.VERIFICATION_REQUIRED
                reasons = list(verification.problems)
                if not result.library_checks:
                    reasons += verification.mismatched_params
                reasons += [str(c) for c in result.library_checks + result.ui_checks if c.readable and not c.ok]
                if expected and verification.stored_tree is None:
                    reasons.append("The stored EQ values could not be read back.")
                if not ui_ok:
                    reasons.insert(0, f"The rack's current preset reads {active!r}, expected '{name}'.")
                result.message = "OpenStudio accepted the import, but it could not be fully verified: " + " ".join(reasons)
            self._emit(result.status, result.message)
            return result
        except BridgeError as exc:
            result.status = (
                ConnectionStatus.CALIBRATION_REQUIRED if exc.code is ErrorCode.CALIBRATION else ConnectionStatus.ERROR
            )
            result.error_code, result.message = exc.code, exc.message
            steps.append(f"Stopped: {exc.code.value}")
            log.warning("apply stopped", extra={"data": {"code": exc.code.value, "steps": steps}})
            self._emit(result.status, exc.message)
            return result
        except Exception as exc:  # noqa: BLE001 - never leave UI in "Applying"
            log.exception("unexpected apply failure")
            result.status, result.error_code = ConnectionStatus.ERROR, ErrorCode.UI_AUTOMATION
            result.message = f"Unexpected error, stopped without further clicks: {exc}"
            self._emit(result.status, result.message)
            return result

    def _preflight(self, opt: ApplyOptions, steps: list[str]):
        install = self.locator.detect_installation()
        proc = self.locator.find_running()
        if proc is None:
            code = ErrorCode.NOT_RUNNING if install.installed else ErrorCode.NOT_INSTALLED
            raise BridgeError(code, "OpenStudio is not running." if install.installed else "OpenStudio is not installed.")
        selectors = self._selectors(proc.version)
        if not selectors.is_calibrated:
            raise BridgeError(
                ErrorCode.CALIBRATION,
                f"OpenStudio {proc.version or '(unknown version)'} has not been calibrated. Run the connection wizard.",
            )
        driver = self._driver_factory(selectors)
        racks = driver.rack_windows(proc.pid)
        if not racks:
            raise BridgeError(ErrorCode.NO_RACK, "No NAM Rack window is open. Open the NAM Rack on your bass track.")
        if len(racks) > 1:
            raise BridgeError(
                ErrorCode.MULTIPLE_RACKS,
                f"{len(racks)} NAM Rack windows are open; ToneMatch AI cannot tell which is the bass rack. "
                "Close the others and try again.",
            )
        if not opt.target_confirmed_by_user:
            raise BridgeError(
                ErrorCode.TARGET_UNCONFIRMED,
                "Confirm that the open NAM Rack window belongs to your bass track (OpenStudio does not show the "
                "track name in that window).",
            )
        self._assert_no_unknown_dialogs(proc.pid, driver)
        transport = driver.transport_state(proc.pid)
        if transport == "active":
            raise BridgeError(ErrorCode.ACTIVE_TRANSPORT, "OpenStudio is playing or recording. Stop the transport first.")
        if transport == "unknown" and not opt.transport_confirmed_safe:
            raise BridgeError(
                ErrorCode.TRANSPORT_UNKNOWN,
                "ToneMatch AI cannot read OpenStudio's transport state. Confirm nothing is recording.",
            )
        steps.append(f"Preflight ok (pid {proc.pid}, version {proc.version}, transport {transport})")
        return proc, driver, racks[0]

    def _assert_no_unknown_dialogs(self, pid: int, driver: UiDriver, allowed: set[str] | None = None) -> None:
        dialogs = driver.unexpected_dialogs(pid, allowed or set())
        if dialogs:
            raise BridgeError(
                ErrorCode.UNKNOWN_DIALOG,
                f"OpenStudio is showing a dialog ToneMatch AI does not recognise: {dialogs}. Please handle it yourself.",
            )

    def _unique_library_name(self, stem: str) -> str:
        existing = library_names(self.library_dirs())
        base = sanitize_preset_name(stem)[:70] or "ToneMatch"
        for i in range(1, 1000):
            candidate = f"{base} - {i:03d}"
            if candidate.casefold() not in existing:
                return candidate
        raise BridgeError(ErrorCode.IMPORT_FAILED, "Could not find a free preset name.")

    def _import(self, pid: int, driver: UiDriver, rack, staged: Path, name: str, opt: ApplyOptions) -> tuple[bool, str]:
        driver.open_preset_library(rack, opt.step_timeout_s)
        driver.click_library_button(rack, "library_import", opt.step_timeout_s)
        driver.submit_file_dialog(pid, "import_file_dialog", staged, opt.step_timeout_s)
        self._assert_no_unknown_dialogs(pid, driver)
        driver.confirm_name_prompt(rack, "import_name_prompt", name, opt.step_timeout_s)
        return driver.wait_library_status(rack, "import", name, opt.import_timeout_s)

    def _backup_current(self, pid: int, driver: UiDriver, rack, opt: ApplyOptions) -> Path:
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
        name = f"ToneMatch Backup {stamp}"
        target = self.paths.backups / f"{name}.ospreset"
        for i in range(2, 100):  # two applies within one second
            if not target.exists():
                break
            name = f"ToneMatch Backup {stamp} ({i})"
            target = self.paths.backups / f"{name}.ospreset"
        if target.exists():
            raise BridgeError(ErrorCode.BACKUP_FAILED, "Backup file name already exists.")
        driver.open_preset_library(rack, opt.step_timeout_s)
        driver.click_library_button(rack, "library_export_current", opt.step_timeout_s)
        driver.confirm_name_prompt(rack, "export_name_prompt", name, opt.step_timeout_s)
        driver.submit_file_dialog(pid, "export_file_dialog", target, opt.step_timeout_s)
        ok, text = driver.wait_library_status(rack, "export", name, opt.step_timeout_s)
        if not ok:
            raise BridgeError(ErrorCode.BACKUP_FAILED, f"OpenStudio reported: {text}")
        try:
            load_preset(target)
        except PresetFormatError as exc:
            raise BridgeError(ErrorCode.BACKUP_FAILED, f"Backup file is not a valid preset: {exc}") from exc
        return target


# --------------------------------------------------------------- calibration
@dataclass
class CalibrationStep:
    key: str
    ok: bool
    detail: str


def calibrate(paths: AppPaths, locator: OpenStudioLocator | None = None, timeout: float = 10.0) -> list[CalibrationStep]:
    """Confirm the source-derived selectors against the running OpenStudio.

    Safe by design: it opens the Preset Library, opens the Import file
    dialog, then *cancels* it (OpenStudio reports "Import canceled") and
    closes the library. Nothing is imported or saved. Results are stored in
    ``config/selectors-<version>.json``.
    """
    locator = locator or OpenStudioLocator()
    out: list[CalibrationStep] = []
    proc = locator.find_running()
    if proc is None:
        return [CalibrationStep("process", False, "OpenStudio is not running.")]
    out.append(CalibrationStep("process", True, f"pid {proc.pid}, version {proc.version}"))
    store = SelectorStore.load(paths.config, proc.version or "unknown")
    driver = PywinautoDriver(store)
    store.confirmed.clear()

    dialogs = driver.unexpected_dialogs(proc.pid, set())
    if dialogs:
        out.append(CalibrationStep("dialogs", False, f"Close these dialogs first: {dialogs}"))
        return out
    racks = driver.rack_windows(proc.pid)
    if len(racks) != 1:
        out.append(CalibrationStep("rack_window", False, f"Expected exactly 1 NAM Rack window, found {len(racks)}."))
        return out
    rack = racks[0]
    store.confirmed["rack_window"] = True
    out.append(CalibrationStep("rack_window", True, f"'{rack.window_text()}'"))

    out.append(CalibrationStep("transport", True, f"transport state reads '{driver.transport_state(proc.pid)}'"))
    active = driver.read_active_preset(rack)
    store.confirmed["active_preset_combo"] = active is not None
    out.append(CalibrationStep("active_preset_combo", active is not None, f"current preset: {active!r}"))

    try:
        driver.open_preset_library(rack, timeout)
        store.confirmed["open_preset_manager"] = store.confirmed["library_import"] = True
        out.append(CalibrationStep("library_import", True, "Preset Library opened; Import button found"))
        store.confirmed["library_export_current"] = driver._exists(rack, "library_export_current") is not None
        out.append(CalibrationStep("library_export_current", store.confirmed["library_export_current"], ""))
        driver.click_library_button(rack, "library_import", timeout)
        cancelled = driver.cancel_file_dialog(proc.pid, "import_file_dialog", timeout)
        store.confirmed["import_file_dialog"] = cancelled
        out.append(CalibrationStep("import_file_dialog", cancelled, "Import dialog opened and cancelled" if cancelled else "Import dialog not found"))
        if cancelled:
            ok, text = driver.wait_library_status(rack, "import", "\x00never", 5.0)
            out.append(CalibrationStep("status_text", "Import canceled" in text, f"status line: {text!r}"))
            store.confirmed["status_text"] = "Import canceled" in text
        driver.close_preset_library(rack, timeout)
    except BridgeError as exc:
        out.append(CalibrationStep("library", False, exc.message))
    path = store.save(paths.config)
    out.append(CalibrationStep("saved", store.is_calibrated, f"selectors saved to {path}"))
    return out
