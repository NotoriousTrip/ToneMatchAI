"""Visual signal chain with editable compressor / drive values.

Compressor -> Drive -> NAM Amp -> Cab IR -> Graphic EQ -> Output

Only the compressor and drive blocks are editable here (the Graphic EQ has
its own sliders below). Ranges are OpenStudio's own (AudioEngine.cpp).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from core.tone_profile import CompressorSettings, DriveSettings
from ui.theme import Knob


def _spin(lo: float, hi: float, value: float, step: float, decimals: int, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(value)
    s.setSuffix(suffix)
    s.setFixedWidth(82)
    s.setAlignment(Qt.AlignCenter)
    return s


def _knobs(pairs: list[tuple[str, QDoubleSpinBox]], columns: int) -> QGridLayout:
    """A grid of knob + caption + value box, one cell per parameter."""
    g = QGridLayout()
    g.setHorizontalSpacing(6)
    g.setVerticalSpacing(2)
    for i, (caption, spin) in enumerate(pairs):
        spin.setAccessibleName(caption)
        r, c = divmod(i, columns)
        cell = QVBoxLayout()
        cell.setSpacing(1)
        cell.addWidget(Knob(spin, 48), 0, Qt.AlignHCenter)
        cap = QLabel(caption)
        cap.setObjectName("knobCaption")
        cap.setAlignment(Qt.AlignCenter)
        cell.addWidget(cap)
        cell.addWidget(spin, 0, Qt.AlignHCenter)
        g.addLayout(cell, r, c)
    return g


class _Block(QFrame):
    def __init__(self, title: str, min_width: int = 95, editable: bool = False) -> None:
        super().__init__()
        self.setObjectName("chainBlock")
        self.setFrameShape(QFrame.StyledPanel)
        self.setMinimumWidth(min_width)
        self.title = QLabel(title)
        self.title.setObjectName("chainTitle" if editable else "chainTitleFixed")
        self.title.setAlignment(Qt.AlignCenter)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(8, 8, 8, 8)
        self.body.setSpacing(6)
        self.body.addWidget(self.title)


class SignalChainWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        c = CompressorSettings()
        d = DriveSettings()

        self.comp_block = _Block("Compressor", 276, editable=True)  # three knobs across
        self.comp_on = QCheckBox("On")
        self.comp_amount = _spin(0, 1, c.amount, 0.05, 2)
        self.comp_attack = _spin(0.1, 50, c.attack_ms, 1, 1, " ms")
        self.comp_release = _spin(50, 1000, c.release_ms, 10, 0, " ms")
        self.comp_mix = _spin(0, 1, c.mix, 0.05, 2)
        self.comp_level = _spin(-18, 18, c.level_db, 0.5, 1, " dB")
        self.comp_block.body.addWidget(self.comp_on, 0, Qt.AlignHCenter)
        self.comp_block.body.addLayout(_knobs([("Amount", self.comp_amount), ("Attack", self.comp_attack),
                                               ("Release", self.comp_release), ("Mix", self.comp_mix),
                                               ("Level", self.comp_level)], 3))
        self.comp_block.body.addStretch(1)

        self.drive_block = _Block("Drive", 188, editable=True)
        self.drive_on = QCheckBox("On")
        self.drive_amount = _spin(0, 1, d.drive, 0.05, 2)
        self.drive_bright = _spin(0, 1, d.bright, 0.05, 2)
        self.drive_level = _spin(-12, 12, d.level_db, 0.5, 1, " dB")
        self.drive_block.body.addWidget(self.drive_on, 0, Qt.AlignHCenter)
        self.drive_block.body.addLayout(_knobs([("Drive", self.drive_amount), ("Bright", self.drive_bright),
                                                ("Level", self.drive_level)], 2))
        self.drive_block.body.addStretch(1)

        self.amp_block = _Block("NAM Amp")
        self.amp_label = QLabel("From the template")
        self.cab_block = _Block("Cab IR")
        self.cab_label = QLabel("From the template")
        self.eq_block = _Block("Graphic EQ")
        self.eq_label = QLabel("Faders below")
        self.out_block = _Block("Output")
        self.out_label = QLabel("Level kept\n(no jumps)")
        for block, label in ((self.amp_block, self.amp_label), (self.cab_block, self.cab_label),
                             (self.eq_block, self.eq_label), (self.out_block, self.out_label)):
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            block.body.addWidget(label, 1)

        row = QHBoxLayout()
        blocks = (self.comp_block, self.drive_block, self.amp_block, self.cab_block, self.eq_block, self.out_block)
        for i, b in enumerate(blocks):
            row.addWidget(b, 1)
            if i < len(blocks) - 1:
                arrow = QLabel("›")
                arrow.setObjectName("chainArrow")
                arrow.setAlignment(Qt.AlignCenter)
                row.addWidget(arrow)

        self.set_dynamics = QCheckBox("Write compressor / drive values (otherwise the template's are kept)")
        self.allow_unverified = QCheckBox("Allow compressor/drive mappings that are not verified yet (verification run)")
        self.verified_note = QLabel()
        self.verified_note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        lay.addWidget(self.set_dynamics)
        lay.addWidget(self.allow_unverified)
        lay.addWidget(self.verified_note)
        self.set_dynamics.toggled.connect(self._sync)
        self.comp_on.toggled.connect(self._sync)
        self.drive_on.toggled.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        on = self.set_dynamics.isChecked()
        self.comp_block.setEnabled(on)
        self.drive_block.setEnabled(on)
        for w in (self.comp_amount, self.comp_attack, self.comp_release, self.comp_mix, self.comp_level):
            w.setEnabled(on and self.comp_on.isChecked())
        for w in (self.drive_amount, self.drive_bright, self.drive_level):
            w.setEnabled(on and self.drive_on.isChecked())

    def set_verified_ids(self, verified: frozenset[str], total: int) -> None:
        if len(verified) >= total:
            self.verified_note.setText("All compressor/drive mappings were verified on a real OpenStudio apply.")
            self.allow_unverified.setVisible(False)
        else:
            self.verified_note.setText(
                f"{len(verified)} of {total} compressor/drive parameters are verified on a real apply; "
                "unverified ones are skipped unless allowed above.")

    # ---------------------------------------------------------------- values
    def compressor(self) -> CompressorSettings | None:
        if not self.set_dynamics.isChecked():
            return None
        return CompressorSettings(enabled=self.comp_on.isChecked(), amount=self.comp_amount.value(),
                                  attack_ms=self.comp_attack.value(), release_ms=self.comp_release.value(),
                                  mix=self.comp_mix.value(), level_db=self.comp_level.value())

    def drive(self) -> DriveSettings | None:
        if not self.set_dynamics.isChecked():
            return None
        return DriveSettings(enabled=self.drive_on.isChecked(), drive=self.drive_amount.value(),
                             bright=self.drive_bright.value(), level_db=self.drive_level.value())

    def set_values(self, comp: CompressorSettings | None, drive: DriveSettings | None) -> None:
        self.set_dynamics.setChecked(comp is not None or drive is not None)
        if comp is not None:
            self.comp_on.setChecked(comp.enabled)
            self.comp_amount.setValue(comp.amount)
            self.comp_attack.setValue(comp.attack_ms)
            self.comp_release.setValue(comp.release_ms)
            self.comp_mix.setValue(comp.mix)
            self.comp_level.setValue(comp.level_db)
        if drive is not None:
            self.drive_on.setChecked(drive.enabled)
            self.drive_amount.setValue(drive.drive)
            self.drive_bright.setValue(drive.bright)
            self.drive_level.setValue(drive.level_db)
        self._sync()

    def set_capture_text(self, amp: str, cab: str | None = None) -> None:
        self.amp_label.setText(amp)
        if cab is not None:
            self.cab_label.setText(cab)
