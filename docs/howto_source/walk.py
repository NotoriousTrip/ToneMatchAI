"""Walk the PACKAGED app through the how-to steps and capture its windows.

Demo data only (C:\\ToneMatchDemo). Parts 1 to 3 never press Apply, Restore or Run checks and never touch OpenStudio;
they work with or without it. Part 1 is a first start, so it uses its own empty data folder.
Parts 4 and 5 need OpenStudio open with ONE NAM Rack and the transport stopped, and nobody using the mouse or keyboard.
Part 4 runs the Connection Wizard (it imports nothing). Part 5 applies a mild demo tone and restores the old one right
after; it adds two presets to OpenStudio's library. Part 5 uses the real %APPDATA%, where the app checks that library.
For each shot a .json holds the positions of named controls, for the numbered markers.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import win32con
import win32gui
import win32process
from pywinauto import Desktop

sys.path.insert(0, str(Path(__file__).parent))
from shot import shot as grab  # noqa: E402

D = Path(r"C:\ToneMatchDemo")
RAW = D / "raw"
EXE = Path(sys.argv[1])
env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL", "QT_", "TONEMATCH"))}
LOCAL = {"1": "Local_first", "4": "Local_openstudio"}.get(sys.argv[2], "Local")
env.update(PATH=r"C:\Windows\System32;C:\Windows", LOCALAPPDATA=str(D / "AppData" / LOCAL), APPDATA=os.environ["APPDATA"] if sys.argv[2] == "5" else str(D / "AppData" / "Roaming"))
desk = Desktop(backend="uia")
proc = main = None


def hwnds():
    out = []
    win32gui.EnumWindows(lambda h, _: out.append(h) if win32gui.IsWindowVisible(h)
                         and win32process.GetWindowThreadProcessId(h)[1] == proc.pid else None, None)
    return out


def wait(fn, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        try:
            r = fn()
            if r:
                return r
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.25)
    if main is not None:
        grab(main.handle, str(RAW / "_timeout.png"))
    raise SystemExit(f"TIMEOUT: {what}")


def start():
    global proc, main
    proc = subprocess.Popen([str(EXE)], env=env, cwd=str(EXE.parent))
    h = wait(lambda: next((h for h in hwnds() if win32gui.GetWindowText(h) == "ToneMatch AI"), None), 60, "main window")
    main = desk.window(handle=h).wrapper_object()
    win32gui.SetWindowPos(h, 0, 20, 10, 1300, 1000, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    time.sleep(2)


def stop():
    main.close()
    proc.wait(40)


def kids(root, kind):
    return root.descendants(control_type=kind)


def ctl(kind, text, root=None, starts=False):
    for e in kids(root or main, kind):
        t = e.window_text()
        if t == text or (starts and t.startswith(text)):
            return e
    return None


def button(text, root=None, starts=False):
    return wait(lambda: ctl("Button", text, root, starts), 15, f"button {text}")


def press(text, root=None, starts=False):
    b = button(text, root, starts)
    threading.Thread(target=b.iface_invoke.Invoke, daemon=True).start()  # modal dialogs block the call
    time.sleep(0.8)


def see(e):
    e.element_info.element.SetFocus()
    time.sleep(0.6)


def scroll_to(y):
    """Scroll the page (focus alone does not). y in pixels from the top."""
    bars = [b for b in kids(main, "ScrollBar") if b.rectangle().height() > 300 and b.is_visible()]
    for b in bars:
        b.iface_range_value.SetValue(y)
    time.sleep(0.6)
    print("scrolled", [b.iface_range_value.CurrentValue for b in bars])


def page(name):
    ctl("ListItem", name).select()
    time.sleep(1)


def shot(name, hwnd=None):
    time.sleep(0.4)
    hwnd = hwnd or main.handle
    x, y = grab(hwnd, str(RAW / f"{name}.png"))
    root = desk.window(handle=hwnd).wrapper_object()
    rects = []
    for e in root.descendants():
        k = e.element_info.control_type
        if k in ("Button", "Edit", "ComboBox", "CheckBox", "ListItem", "Text", "Table", "Spinner", "Slider", "Group", "Document", "DataItem"):
            r = e.rectangle()
            if r.width() > 0 and e.is_visible():
                rects.append([k, e.window_text()[:160], r.left - x, r.top - y, r.width(), r.height()])
    (RAW / f"{name}.json").write_text(json.dumps(rects, ensure_ascii=False, indent=0), encoding="utf-8")
    print("shot", name, flush=True)


def new_window(action):
    before = set(hwnds())
    action()
    return wait(lambda: next(iter(set(hwnds()) - before), None), 20, "new window")


def choose_file(button_text, path):
    dlg = new_window(lambda: press(button_text))
    time.sleep(1)
    win32gui.SendMessage(win32gui.GetDlgItem(dlg, 1148), win32con.WM_SETTEXT, 0, str(path))
    win32gui.PostMessage(dlg, win32con.WM_COMMAND, 1, 0)
    wait(lambda: not win32gui.IsWindow(dlg), 10, "file dialog to close")
    time.sleep(0.8)


def set_mode(index):
    want = ("Title + Artist", "Audio", "Hybrid")[index]
    for _ in range(4):  # a key sent right after the list opens can get lost
        c = wait(lambda: kids(main, "ComboBox")[0], 15, "mode box")
        pop = new_window(c.expand)
        time.sleep(0.5)
        for key in [win32con.VK_HOME] + [win32con.VK_DOWN] * index + [win32con.VK_RETURN]:
            for msg in (win32con.WM_KEYDOWN, win32con.WM_KEYUP):
                win32gui.PostMessage(pop, msg, key, 1)
            time.sleep(0.25)
        time.sleep(1)
        got = wait(lambda: kids(main, "ComboBox")[0].selected_text(), 10, "mode text")
        print("mode", got)
        if got == want:
            return
    raise SystemExit(f"mode is {got}, not {want}")


def log():
    for e in kids(main, "Edit") + kids(main, "Document"):
        try:
            v = e.iface_value.CurrentValue
        except Exception:  # noqa: BLE001
            continue
        if "suggestion for" in v or "analysing" in v or "Generating" in v:
            return v
    return ""


def run(button_text, marker, timeout):
    n = len(log())
    press(button_text)
    wait(lambda: marker in log()[n:] and button(button_text).is_enabled(), timeout, f"{button_text} result")
    time.sleep(0.8)


def set_edit(e, text):
    e.iface_value.SetValue(text)
    time.sleep(0.2)


def edit_after(label):
    """The text box on the same row, right of a label."""
    lab = wait(lambda: ctl("Text", label), 10, label).rectangle()
    c = [e for e in kids(main, "Edit") if abs(e.rectangle().mid_point().y - lab.mid_point().y) < 14 and e.rectangle().left > lab.left]
    return min(c, key=lambda e: e.rectangle().left)


def part1():
    start()
    dlg = wait(lambda: next((h for h in hwnds() if h != main.handle and win32gui.GetWindowText(h) == "Welcome"), None), 30, "welcome")
    time.sleep(1)
    shot("01_welcome", dlg)
    # Yes/No when OpenStudio and a rack are open, otherwise a plain OK
    root = desk.window(handle=dlg).wrapper_object()
    press("No" if ctl("Button", "No", root) else "OK", root)
    page("OpenStudio Connection")
    shot("02_connection_first")
    wiz = new_window(lambda: press("Connection Wizard…"))
    time.sleep(1)
    shot("03_wizard", wiz)
    press("Close", desk.window(handle=wiz).wrapper_object())
    time.sleep(1)
    page("My Equipment")
    shot("04_equipment")
    choose_file("Import recording…", D / "Music" / "My dry bass.wav")
    time.sleep(4)
    shot("05_equipment_sample")
    scroll_to(max(b.iface_range_value.CurrentMaximum for b in kids(main, "ScrollBar")))
    shot("06_equipment_lower")
    stop()


def part2():
    start()
    shot("10_tonegen_start")
    set_mode(0)
    set_edit(edit_after("Artist"), "James Jamerson")
    shot("11_title_filled")
    run("Suggest", "Analysis method", 60)
    shot("12_title_chain")
    see(button("Generate"))
    set_edit(edit_after("Preset name:"), "Jamerson style")
    see(button("Generate"))
    shot("13_eq_and_actions")
    run("Generate", "Generated", 60)
    shot("14_generated")
    for mode, name, tag in ((1, "Funky Boxstep audio", "15_audio"), (2, "Funky Boxstep hybrid", "17_hybrid")):
        see(wait(lambda: kids(main, "ComboBox")[0], 10, "mode"))
        set_mode(mode)
        if mode == 1:
            choose_file("Choose song…", D / "Music" / "Funky Boxstep - Kevin MacLeod.mp3")
        shot(tag + "_ready")
        run("Analyze", "Analysis method", 300)
        shot(tag + "_done")
        see(button("Generate"))
        set_edit(edit_after("Preset name:"), name)
        run("Generate", "Generated", 60)
        shot(tag + "_log")
    page("Preset Library")
    time.sleep(1)
    row = wait(lambda: next(e for e in main.descendants() if e.window_text() == "Jamerson style"
                            and e.element_info.control_type in ("DataItem", "Custom")), 10, "library row")
    row.iface_selection_item.Select()
    time.sleep(1)
    set_edit(edit_after("Tags"), "motown, fingerstyle")
    set_edit(edit_after("Song"), "Demo song")
    ctl("CheckBox", "Favorite").iface_toggle.Toggle()
    press("Save details")
    time.sleep(1)
    shot("20_library")
    page("Settings")
    shot("21_settings")
    page("OpenStudio Connection")
    press("Refresh")
    time.sleep(4)
    shot("22_connection_ok")
    stop()


def part3():
    """The shots that need the page scrolled to the top, and the whole signal chain. Run after part 2."""
    for mode, tag in ((1, "15_audio"), (2, "17_hybrid")):
        start()
        set_mode(0)
        set_mode(mode)
        choose_file("Choose song…", D / "Music" / "Funky Boxstep - Kevin MacLeod.mp3")
        if mode == 2:
            set_edit(edit_after("Artist"), "James Jamerson")
        shot(tag + "_ready")
        n = len(log())
        press("Analyze")
        wait(lambda: "Analysis method" in log()[n:], 200, "analysis")
        time.sleep(1)
        shot(tag + "_done")
        stop()
    start()
    set_mode(0)
    set_edit(edit_after("Artist"), "James Jamerson")
    run("Suggest", "Analysis method", 60)
    comp_on = min((e for e in kids(main, "CheckBox") if e.window_text() == "On"), key=lambda e: e.rectangle().left)
    if not comp_on.iface_toggle.CurrentToggleState:
        comp_on.iface_toggle.Toggle()  # the picture shows one pedal on and one off
    scroll_to(330)
    shot("13_signal_chain")
    stop()


def part4():
    """First start with OpenStudio and the rack open: welcome, wizard with its results, Connected. Needs an empty folder."""
    start()
    dlg = wait(lambda: next((h for h in hwnds() if h != main.handle and win32gui.GetWindowText(h) == "Welcome"), None), 30, "welcome")
    time.sleep(1)
    shot("01_welcome_open", dlg)
    wiz = new_window(lambda: press("Yes", desk.window(handle=dlg).wrapper_object()))
    time.sleep(1)
    root = desk.window(handle=wiz).wrapper_object()

    def text():
        return "\n".join(e.iface_value.CurrentValue for e in kids(root, "Edit") + kids(root, "Document"))
    press("Run checks", root)
    wait(lambda: "selectors saved" in text() or "FAIL" in text(), 90, "wizard result")
    time.sleep(1)
    print(text())
    shot("03_wizard_done", wiz)
    press("Close", root)
    time.sleep(4)
    page("OpenStudio Connection")
    time.sleep(3)
    shot("06_connected")
    stop()


def rack_window():
    return next(w for w in desk.windows(visible_only=True) if w.window_text() == "OpenStudio NAM Rack")


def finished(n):
    """The result line in the log, once the run is over."""
    new = log_text()[n:]
    return next((x for x in new.splitlines() if x.startswith(("Preset Applied:", "Verification Required:", "Error:", "Calibration Required:"))), None)


def log_text():
    b = button("Restore Previous Tone").rectangle()
    e = next(e for e in kids(main, "Edit") + kids(main, "Document") if e.rectangle().top > b.bottom - 5 and e.rectangle().width() > 600)
    return e.iface_value.CurrentValue


def part5():
    """Apply a mild, quieter, EQ-only tone, then go straight back."""
    start()
    page("Tone Generator")
    set_mode(0)
    choose_file("Browse…", D / "AppData" / "Roaming" / "OpenStudio" / "Presets" / "OpenStudio_NAM_Rack" / "My bass amp.ospreset")
    press("Flat")
    for band, db in (("500 gain", -1), ("4k gain", -2), ("8k gain", -2)):
        ctl("Slider", band).iface_range_value.SetValue(db * 2)
    assert not any(e.iface_toggle.CurrentToggleState for e in kids(main, "CheckBox") if e.window_text() == "On"), "a pedal is on"
    set_edit(edit_after("Preset name:"), "ToneMatch how-to demo")
    safety = ctl("CheckBox", "The single open", starts=True)
    if not safety.iface_toggle.CurrentToggleState:
        safety.iface_toggle.Toggle()
    see(button("Generate"))
    n = len(log_text())
    q = new_window(lambda: press("Apply to OpenStudio"))
    time.sleep(0.8)
    shot("30_noise_check", q)
    press("Yes", desk.window(handle=q).wrapper_object())
    print(wait(lambda: finished(n), 150, "apply result"))
    time.sleep(2)
    shot("31_applied")
    shot("32_rack_applied", rack_window().handle)
    print(log_text()[n:])
    n = len(log_text())
    q = new_window(lambda: press("Restore Previous Tone"))
    time.sleep(0.8)
    shot("33_go_back", q)
    press("Yes", desk.window(handle=q).wrapper_object())
    print(wait(lambda: finished(n), 150, "restore result"))
    time.sleep(2)
    shot("34_restored")
    shot("35_rack_restored", rack_window().handle)
    print(log_text()[n:])
    stop()


{"1": part1, "2": part2, "3": part3, "4": part4, "5": part5}[sys.argv[2]]()
