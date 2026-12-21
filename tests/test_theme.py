"""UI theme: assets ship with the app, the stylesheet resolves its images, knobs drive their spin boxes."""
from __future__ import annotations

import os

from PySide6.QtWidgets import QApplication, QDoubleSpinBox


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_theme_assets_exist_and_stylesheet_points_at_them():
    from ui.main_window import load_stylesheet
    from ui.theme import theme_dir

    for name in ("pattern.png", "toggle_on.svg", "toggle_off.svg", "toggle_on_disabled.svg",
                 "toggle_off_disabled.svg", "arrow_down.svg", "spin_up.svg", "spin_down.svg"):
        assert (theme_dir() / name).is_file(), name
    qss = load_stylesheet()
    assert "@THEME@" not in qss and theme_dir().as_posix() in qss


def test_knob_sets_its_spin_box_and_follows_enabled_state():
    _app()
    from ui.theme import Knob

    spin = QDoubleSpinBox()
    spin.setRange(-18, 18)
    spin.setValue(0)
    knob = Knob(spin)
    knob._set_frac(1.0)
    assert spin.value() == 18
    knob._set_frac(0.25)
    assert spin.value() == -9
    knob.mouseDoubleClickEvent(None)
    assert spin.value() == 0           # back to the value it had when bound
    spin.setEnabled(False)
    assert not knob.isEnabled()


def test_signal_chain_values_unchanged_by_knobs():
    _app()
    from core.tone_profile import CompressorSettings, DriveSettings
    from ui.signal_chain import SignalChainWidget

    w = SignalChainWidget()
    comp = CompressorSettings(enabled=True, amount=0.4, attack_ms=12.0, release_ms=200.0, mix=0.5, level_db=-2.0)
    drive = DriveSettings(enabled=False, drive=0.2, bright=0.6, level_db=1.5)
    w.set_values(comp, drive)
    assert w.compressor() == comp and w.drive() == drive


def test_pattern_and_banner_paint():
    _app()
    from ui.theme import HeaderBanner, PatternBackground

    for cls in (PatternBackground, HeaderBanner):
        w = cls()
        w.resize(800, 64)
        assert not w.grab().isNull()
