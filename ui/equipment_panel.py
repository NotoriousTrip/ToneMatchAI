"""My Equipment screen: equipment profiles, each with the user's own dry bass sample.

ToneMatch AI compares a song's bass with *your* bass played dry (DI, no
amp/cab/effects). Here the user can:

* **Record** 20-30 s through any Windows input (e.g. the JOYO BA-30 over USB)
  with Qt Multimedia, saved as a 24-bit WAV in ``<data>\\captures``;
* **Import** an existing recording (WAV/FLAC/MP3/...);
* go back to the **synthetic stand-in** (clearly labelled as not a real bass).

It also shows the optional bass-separation status and offers the one-time
model download.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.analysis_pipeline import get_user_sample, set_user_sample
from core.app_paths import AppPaths
from core.audio_analyzer import AnalysisError, analyze
from core.audio_loader import SUPPORTED_EXTENSIONS, AudioLoadError, load_audio
from core.standin_di import STANDIN_LABEL
from core.tone_safety import HOT_PEAK_DBFS, measure_level
from core.stem_separator import separation_status, setup_label, setup_separation
from core.equipment_profiles import EquipmentProfiles, ProfileError
from ui.audio_player import AudioPlayer
from ui.capture_library_panel import CaptureLibraryPanel
from ui.workers import Worker

MAX_RECORD_S = 90
SR = 44100


FIELDS = (("instrument", "Bass"), ("pickup", "Pickup"), ("amplifier_interface", "Amp / interface"),
          ("connection", "Connection"), ("tone_preferences", "Tone preferences"))


class EquipmentPanel(QWidget):
    def __init__(self, paths: AppPaths, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.paths = paths
        self.pool = QThreadPool.globalInstance()
        self._source = None
        self._io = None
        self._fmt = None
        self._buf = bytearray()
        self._checked: Path | None = None   # sample whose level check is shown
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

        self.profiles = EquipmentProfiles(paths)
        self.profile_combo = QComboBox()
        self.profile_combo.setAccessibleName("Equipment profile")
        self.profile_combo.currentTextChanged.connect(self._profile_selected)
        new_btn = QPushButton("New…")
        new_btn.clicked.connect(self.new_profile)
        ren_btn = QPushButton("Rename…")
        ren_btn.clicked.connect(self.rename_profile)
        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self.delete_profile)
        self.fields = {key: QLineEdit() for key, _ in FIELDS}
        save_eq = QPushButton("Save equipment")
        save_eq.clicked.connect(self.save_equipment)
        self.profile_msg = QLabel("")
        eq = QGroupBox("Equipment profile (each profile keeps its own dry bass sample)")
        el = QVBoxLayout(eq)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Profile:"))
        prow.addWidget(self.profile_combo, 1)
        for b in (new_btn, ren_btn, del_btn):
            prow.addWidget(b)
        el.addLayout(prow)
        form = QFormLayout()
        for key, label in FIELDS:
            form.addRow(label, self.fields[key])
        el.addLayout(form)
        srow = QHBoxLayout()
        srow.addWidget(save_eq)
        srow.addWidget(self.profile_msg, 1)
        el.addLayout(srow)

        self.sample_label = QLabel()
        self.sample_label.setWordWrap(True)
        self.check_label = QLabel()
        self.check_label.setWordWrap(True)
        imp = QPushButton("Import recording…")
        imp.clicked.connect(self.import_sample)
        standin = QPushButton("Use synthetic stand-in")
        standin.clicked.connect(lambda: self._set_sample(None))
        self.preview_btn = QPushButton("▶ Preview sample")
        self.preview_btn.clicked.connect(self.preview_sample)
        self.player = AudioPlayer()
        self.device_combo = QComboBox()
        self.record_btn = QPushButton("● Record")
        self.record_btn.clicked.connect(self.toggle_record)
        self.level_label = QLabel("")

        sbox = QGroupBox("Your dry bass sample (DI: no amp, cab or effects)")
        sl = QVBoxLayout(sbox)
        how = QLabel(
            "Play 20-30 s of open strings and a few notes across the neck, at your normal volume, with the "
            "amp/interface's tone controls flat. Input peaks around -12 to -6 dBFS are ideal.")
        how.setWordWrap(True)
        sl.addWidget(how)
        sl.addWidget(self.sample_label)
        row = QHBoxLayout()
        row.addWidget(imp)
        row.addWidget(standin)
        row.addWidget(self.preview_btn)
        row.addStretch(1)
        sl.addLayout(row)
        sl.addWidget(self.player)
        rec = QHBoxLayout()
        rec.addWidget(QLabel("Input:"))
        rec.addWidget(self.device_combo, 1)
        rec.addWidget(self.record_btn)
        rec.addWidget(self.level_label)
        sl.addLayout(rec)
        sl.addWidget(self.check_label)

        self.sep_label = QLabel()
        self.sep_label.setWordWrap(True)
        self.download_btn = QPushButton()
        self.download_btn.clicked.connect(self.download)
        mbox = QGroupBox("Bass separation (optional)")
        ml = QVBoxLayout(mbox)
        ml.addWidget(self.sep_label)
        ml.addWidget(self.download_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(eq)
        lay.addWidget(sbox)
        lay.addWidget(mbox)
        self.captures = CaptureLibraryPanel(paths.root)
        lay.addWidget(self.captures)
        lay.addStretch(1)
        self._load_devices()
        self._reload_profiles()
        self.refresh()

    # ------------------------------------------------------------ profiles
    def _reload_profiles(self) -> None:
        self.profiles = EquipmentProfiles(self.paths)
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(self.profiles.names())
        self.profile_combo.setCurrentText(self.profiles.active)
        self.profile_combo.blockSignals(False)
        self._show_equipment()

    def _show_equipment(self) -> None:
        eq = self.profiles.equipment()
        for key, _ in FIELDS:
            v = eq.get(key, "")
            self.fields[key].setText(", ".join(v) if isinstance(v, list) else str(v))

    def _profile_selected(self, name: str) -> None:
        if not name or name == self.profiles.active:
            return
        self.profiles.set_active(name)
        self.profile_msg.setText(f"Active profile: {name}")
        self._show_equipment()
        self.refresh()
        self._check_current()

    def save_equipment(self) -> None:
        eq = self.profiles.equipment()
        for key, _ in FIELDS:
            text = self.fields[key].text().strip()
            eq[key] = [t.strip() for t in text.split(",") if t.strip()] if key == "tone_preferences" else text
        self.profiles.set_equipment(eq)
        self.profile_msg.setText(f"Saved '{self.profiles.active}'.")

    def new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "New equipment profile", "Name (copies the current equipment):")
        if not ok:
            return
        try:
            self.profiles.create(name)
            self.profiles.set_active(name.strip())
        except ProfileError as exc:
            self.profile_msg.setText(f"⚠ {exc}")
            return
        self._reload_profiles()
        self.refresh()
        self._check_current()

    def rename_profile(self) -> None:
        old = self.profiles.active
        name, ok = QInputDialog.getText(self, "Rename profile", "New name:", text=old)
        if not ok:
            return
        try:
            self.profiles.rename(old, name)
        except ProfileError as exc:
            self.profile_msg.setText(f"⚠ {exc}")
            return
        self._reload_profiles()

    def delete_profile(self) -> None:
        name = self.profiles.active
        if QMessageBox.question(self, "Delete profile", f"Delete the equipment profile '{name}'? "
                                "Its recorded sample file stays on disk.") != QMessageBox.Yes:
            return
        try:
            self.profiles.delete(name)
        except ProfileError as exc:
            self.profile_msg.setText(f"⚠ {exc}")
            return
        self._reload_profiles()
        self.refresh()
        self._check_current()

    def preview_sample(self) -> None:
        s = get_user_sample(self.paths)
        if s is None:
            self.player.label.setText("No recorded sample in this profile (the stand-in is generated on the fly).")
            return
        self.player.play(s, f"Your dry sample: {s.name}")

    # ------------------------------------------------------------ state
    def refresh(self) -> None:
        s = get_user_sample(self.paths)
        prof = f"Profile <b>{self.profiles.active}</b>: "
        self.sample_label.setText(prof + (f"<b>{s.name}</b><br>{s}" if s else f"<b>{STANDIN_LABEL}</b>"))
        self.preview_btn.setEnabled(s is not None)
        ok, msg = separation_status(self.paths)
        self.sep_label.setText(msg)
        self.download_btn.setText(setup_label(self.paths))
        self.download_btn.setVisible(not ok)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._check_current()
        super().showEvent(event)

    def _check_current(self) -> None:
        """Also check a sample that was recorded earlier (or with an older version)."""
        s = get_user_sample(self.paths)
        if s != self._checked:
            self._start_check(s)

    def _set_sample(self, path: Path | None, recorded_peak: float = 0.0) -> None:
        set_user_sample(self.paths, path)
        self.refresh()
        self._start_check(path, recorded_peak)

    def _start_check(self, path: Path | None, recorded_peak: float = 0.0) -> None:
        self._checked = path
        self.check_label.setText("")
        if path:
            self.check_label.setText("Checking the recording…")
            w = Worker(self._check, path, recorded_peak)
            w.signals.finished.connect(lambda text: self.check_label.setText(text) if self._checked == path else None)
            w.signals.failed.connect(lambda tb: self.check_label.setText(tb.strip().splitlines()[-1]))
            self.pool.start(w)

    @staticmethod
    def _check(path: Path, recorded_peak: float = 0.0) -> str:
        try:
            clip = load_audio(path)
            a = analyze(clip.samples, clip.sr)
            level = measure_level(load_audio(path, mono=False).samples, recorded_peak)
        except (AudioLoadError, AnalysisError) as exc:
            return f"⚠ This recording cannot be used: {exc}"
        peak = level.peak_dbfs
        notes = [f"{clip.duration_s:.1f} s, {a.active_seconds:.1f} s of playing, peak {peak:.1f} dBFS."]
        notes += [f"⚠ {w}" for w in level.warnings]
        if peak < -30:
            notes.append("⚠ Very quiet; turn the input up.")
        if a.active_seconds < 10:
            notes.append("⚠ Less than 10 s of playing; 20-30 s gives a steadier match.")
        notes += [f"⚠ {w}" for w in a.warnings]
        return " ".join(notes)

    def import_sample(self) -> None:
        exts = " ".join(f"*{e}" for e in SUPPORTED_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "Choose your dry bass recording", "", f"Audio ({exts})")
        if path:
            self._set_sample(Path(path))

    # ------------------------------------------------------------ recording
    def _load_devices(self) -> None:
        try:
            from PySide6.QtMultimedia import QMediaDevices

            devices = QMediaDevices.audioInputs()
        except Exception:  # noqa: BLE001 - Qt Multimedia backend unavailable
            devices = []
        self.device_combo.clear()
        for d in devices:
            self.device_combo.addItem(d.description(), d)
        if not devices:
            self.device_combo.addItem("(no audio input found)", None)
            self.record_btn.setEnabled(False)

    def toggle_record(self) -> None:
        if self._source is None:
            self._start()
        else:
            self._stop()

    def _start(self) -> None:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource

        dev = self.device_combo.currentData()
        if dev is None:
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(SR)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self._fmt = fmt
        self._buf = bytearray()
        self._source = QAudioSource(dev, fmt, self)
        self._io = self._source.start()
        self._io.readyRead.connect(lambda: self._buf.extend(self._io.readAll().data()))
        self._elapsed = 0.0
        self._timer.start()
        self.record_btn.setText("■ Stop")

    def _channels(self) -> np.ndarray:
        """What was recorded so far, shape (n, channels)."""
        from PySide6.QtMultimedia import QAudioFormat

        f = self._fmt.sampleFormat()
        raw = bytes(self._buf)
        if f == QAudioFormat.SampleFormat.Float:
            x = np.frombuffer(raw[: len(raw) // 4 * 4], dtype="<f4")
        elif f == QAudioFormat.SampleFormat.Int32:
            x = np.frombuffer(raw[: len(raw) // 4 * 4], dtype="<i4") / 2**31
        elif f == QAudioFormat.SampleFormat.Int16:
            x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2") / 2**15
        else:  # UInt8
            x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
        ch = max(1, self._fmt.channelCount())
        return x[: len(x) // ch * ch].reshape(-1, ch).astype(np.float32)

    def _tick(self) -> None:
        self._elapsed += 0.2
        tail = self._channels()[-int(0.3 * self._fmt.sampleRate()):] if self._buf else np.zeros(1)
        peak = 20 * np.log10(max(float(np.max(np.abs(tail))) if tail.size else 0.0, 1e-9))
        self.level_label.setText(f"{self._elapsed:4.1f} s   peak {peak:5.1f} dBFS"
                                 + ("  ⚠ too hot" if peak > HOT_PEAK_DBFS else ""))
        if self._elapsed >= MAX_RECORD_S:
            self._stop()

    def _stop(self) -> None:
        import soundfile as sf

        self._timer.stop()
        self._source.stop()
        raw = self._channels()
        x = raw.mean(axis=1)
        sr = self._fmt.sampleRate()
        self._source = self._io = None
        self.record_btn.setText("● Record")
        if len(x) < sr:
            self.check_label.setText("⚠ Recording too short; nothing saved.")
            return
        target = self.paths.captures / f"My dry bass {datetime.now():%Y-%m-%d %H%M%S}.wav"
        sf.write(str(target), x, sr, subtype="PCM_24")
        self._set_sample(target, float(np.max(np.abs(raw))))

    # ------------------------------------------------------------ model
    def download(self) -> None:
        self.download_btn.setEnabled(False)
        self.sep_label.setText("Starting the download…")
        w = Worker(setup_separation, self.paths, with_progress=True)
        w.signals.progress.connect(lambda f, m: self.sep_label.setText(f"{f * 100:.0f} %  {m}"))
        w.signals.finished.connect(lambda _r: (self.download_btn.setEnabled(True), self.refresh()))
        w.signals.failed.connect(lambda tb: (self.download_btn.setEnabled(True),
                                             self.sep_label.setText("Download failed: " + tb.strip().splitlines()[-1])))
        self.pool.start(w)
