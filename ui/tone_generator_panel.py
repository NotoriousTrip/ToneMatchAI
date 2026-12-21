"""Tone Generator screen (Phase 2): a minimal Graphic EQ editor.

The user picks a template preset from OpenStudio's NAM Rack Preset Library
(or any ``.ospreset`` saved there), sets the nine Graphic EQ bands, HPF/LPF,
level and on/off, then:

* **Generate** - writes a new import bundle (template + EQ) to
  ``<data>\\presets``. Nothing in OpenStudio changes.
* **Apply to OpenStudio** - generates, then imports through the same bridge
  as the Connection screen and verifies the stored EQ values.
* **Restore Previous Tone** - imports the backup made before the last Apply.

All file and UI-automation work runs on a worker thread.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.analysis_pipeline import get_user_sample, run_analysis
from core.app_paths import AppPaths, sanitize_preset_name
from core.audio_analyzer import AnalysisError
from core.audio_loader import SUPPORTED_EXTENSIONS, AudioLoadError
from core.standin_di import STANDIN_LABEL
from core.stem_separator import separation_status
from core.tone_profile import BAND_LABELS, GRAPHIC_EQ_BANDS_HZ, ToneProfile
from integrations.openstudio_bridge import ApplyOptions, ApplyResult, ConnectionStatus, OpenStudioBridge
from integrations.openstudio_preset import PresetFormatError, load_preset
from core.capture_manager import CaptureLibrary
from core.tone_modes import MODE_LABELS, ToneSuggestion, suggest_audio, suggest_hybrid, suggest_title
from integrations.noise_check import limit_to_template, noise_check
from integrations.tone_translation import (
    DYNAMICS_PARAM_RANGES,
    VERIFIED_DYNAMICS_PARAMS,
    GeneratedPreset,
    generate_from_template,
)
from ui.connection_panel import STATUS_COLORS
from core.eq_preview import PREVIEW_LABEL, render_preview, render_section
from core.equipment_profiles import EquipmentProfiles
from core.preset_database import PresetDatabase, PresetRecord, is_own_preset_file
from core.settings import Settings
from ui.audio_player import AudioPlayer
from ui.signal_chain import SignalChainWidget
from ui.theme import FaderSlider
from ui.workers import Worker

MODE_HELP = {
    "title": "Uses the local gear database (or a genre estimate). No audio is analysed.",
    "audio": "Analyses the song's separated bass against your dry sample.",
    "hybrid": "Audio decides EQ/compression/drive; gear info picks the amp capture.",
}

STEPS_PER_DB = 2  # sliders move in 0.5 dB steps


class DbSlider(QWidget):
    """Vertical slider with a value label, in dB."""

    def __init__(self, caption: str, lo: float = -12.0, hi: float = 12.0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slider = FaderSlider(Qt.Vertical)
        self.slider.setRange(int(lo * STEPS_PER_DB), int(hi * STEPS_PER_DB))
        self.slider.setTickPosition(QSlider.TicksBothSides)
        self.slider.setTickInterval(6 * STEPS_PER_DB)
        self.slider.setMinimumHeight(160)
        self.slider.setMinimumWidth(48)
        self.slider.setAccessibleName(f"{caption} gain")
        self.value_label = QLabel()
        self.value_label.setObjectName("dbValue")
        self.value_label.setAlignment(Qt.AlignCenter)
        cap = QLabel(caption)
        cap.setObjectName("dbCaption")
        cap.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addWidget(self.value_label, 0, Qt.AlignHCenter)
        lay.addWidget(self.slider, 1, alignment=Qt.AlignHCenter)
        lay.addWidget(cap)
        self.slider.valueChanged.connect(self._update)
        self._update()

    def _update(self) -> None:
        self.value_label.setText(f"{self.value():+.1f}")

    def value(self) -> float:
        return self.slider.value() / STEPS_PER_DB

    def set_value(self, db: float) -> None:
        self.slider.setValue(round(db * STEPS_PER_DB))


class ToneGeneratorPanel(QWidget):
    def __init__(self, bridge: OpenStudioBridge, paths: AppPaths, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bridge, self.paths = bridge, paths
        self.pool = QThreadPool.globalInstance()
        self.generated: GeneratedPreset | None = None
        self._busy = False
        self._allow_unverified = False
        self.settings = Settings(paths)
        self.db = PresetDatabase(paths.root)
        self.suggestion: ToneSuggestion | None = None
        self.editing_id: int | None = None     # set when a library preset is reopened for editing
        self._job_meta: dict = {}

        # -- song analysis (Phase 3)
        self.song_path: Path | None = None
        self.song_label = QLabel("No song chosen.")
        self.song_label.setWordWrap(True)
        song_btn = QPushButton("Choose song…")
        song_btn.clicked.connect(self.choose_song)
        self.entire_song = QCheckBox("Entire song")
        self.entire_song.setChecked(False)
        self.start_s = self._spin(0, 3600, 30, " s", step=1, decimals=1)
        self.end_s = self._spin(1, 3600, 60, " s", step=1, decimals=1)
        self.entire_song.toggled.connect(lambda on: (self.start_s.setEnabled(not on), self.end_s.setEnabled(not on)))
        self.allow_drive = QCheckBox("Allow drive")
        self.allow_drive.setToolTip("Off: the drive pedal is never switched on for you. On: it is used, gently, when the "
                                    "song's bass is clearly distorted. Drive can sound like static while you play.")
        self.sample_label = QLabel()
        self.sample_label.setWordWrap(True)
        self.intensity = QSlider(Qt.Horizontal)
        self.intensity.setRange(0, 100)
        self.intensity.setValue(int(self.settings.get("matching_intensity_pct")))
        self.intensity.setAccessibleName("Matching intensity")
        self.intensity_label = QLabel(f"{self.intensity.value()} %")
        self.intensity.valueChanged.connect(lambda v: self.intensity_label.setText(f"{v} %"))
        self.preview_song_btn = QPushButton("▶ Song section")
        self.preview_song_btn.clicked.connect(self.preview_song)
        self.preview_eq_btn = QPushButton("▶ EQ-only preview")
        self.preview_eq_btn.setToolTip("Your dry sample through the Graphic EQ below only: no amp capture, cab, "
                                       "compressor or drive. " + PREVIEW_LABEL + ".")
        self.preview_eq_btn.clicked.connect(self.preview_eq)
        self.player = AudioPlayer()
        self.analyze_btn = QPushButton("Analyze")
        self.analyze_btn.setObjectName("primary")
        self.analyze_btn.clicked.connect(self.analyze)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress_msg = QLabel("")
        self.sep_label = QLabel()
        self.sep_label.setWordWrap(True)

        # -- mode (Phase 4)
        self.mode_combo = QComboBox()
        for key, label in MODE_LABELS.items():
            self.mode_combo.addItem(label, key)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData("hybrid"))
        self.mode_combo.setAccessibleName("Suggestion mode")
        self.artist_edit = QLineEdit()
        self.artist_edit.setPlaceholderText("e.g. James Jamerson")
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("optional")
        self.genre_edit = QLineEdit()
        self.genre_edit.setPlaceholderText("optional, e.g. funk, motown, metal")
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)

        abox = QGroupBox("Suggest a tone (fills the chain and EQ below; you can tweak them before applying)")
        outer = QVBoxLayout(abox)
        mg = QGridLayout()
        ag = QGridLayout()
        outer.addLayout(mg)
        outer.addLayout(ag)
        self.mode_help = QLabel()
        self.mode_help.setWordWrap(True)
        mg.addWidget(QLabel("Mode"), 0, 0)
        mg.addWidget(self.mode_combo, 0, 1)
        mg.addWidget(self.mode_help, 0, 2, 1, 4)
        mg.addWidget(QLabel("Artist"), 1, 0)
        mg.addWidget(self.artist_edit, 1, 1)
        mg.addWidget(QLabel("Title"), 1, 2)
        mg.addWidget(self.title_edit, 1, 3)
        mg.addWidget(QLabel("Genre"), 1, 4)
        mg.addWidget(self.genre_edit, 1, 5)
        mg.setColumnStretch(1, 1)
        mg.setColumnStretch(3, 1)
        mg.setColumnStretch(5, 1)
        self._song_widgets = [song_btn, self.song_label, self.start_s, self.end_s, self.entire_song,
                              self.sample_label, self.intensity, self.intensity_label, self.preview_song_btn,
                              self.allow_drive]
        ag.addWidget(song_btn, 0, 0)
        ag.addWidget(self.song_label, 0, 1, 1, 5)
        ag.addWidget(QLabel("Section from"), 1, 0)
        ag.addWidget(self.start_s, 1, 1)
        ag.addWidget(QLabel("to"), 1, 2)
        ag.addWidget(self.end_s, 1, 3)
        ag.addWidget(self.entire_song, 1, 4)
        ag.addWidget(self.allow_drive, 1, 5)
        ag.addWidget(QLabel("Your dry bass:"), 2, 0)
        ag.addWidget(self.sample_label, 2, 1, 1, 5)
        ag.addWidget(QLabel("Intensity"), 3, 0)
        ag.addWidget(self.intensity, 3, 1, 1, 3)
        ag.addWidget(self.intensity_label, 3, 4)
        ag.addWidget(self.analyze_btn, 3, 5)
        ag.addWidget(self.progress, 4, 0, 1, 2)
        ag.addWidget(self.progress_msg, 4, 2, 1, 4)
        ag.addWidget(self.sep_label, 5, 0, 1, 6)
        prow = QHBoxLayout()
        prow.addWidget(self.preview_song_btn)
        prow.addWidget(self.preview_eq_btn)
        prow.addWidget(self.player, 1)
        ag.addLayout(prow, 6, 0, 1, 6)
        ag.setColumnStretch(5, 1)

        # -- template
        self.template_combo = QComboBox()
        self.template_combo.setMinimumWidth(320)
        self.template_combo.currentIndexChanged.connect(self._template_changed)
        reload_btn = QPushButton("Refresh list")
        reload_btn.clicked.connect(self.reload_templates)
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self.browse_template)
        self.template_info = QLabel("")
        self.template_info.setWordWrap(True)
        self.template_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        tbox = QGroupBox("Template preset (from OpenStudio's NAM Rack Preset Library)")
        tl = QVBoxLayout(tbox)
        row = QHBoxLayout()
        row.addWidget(self.template_combo, 1)
        row.addWidget(reload_btn)
        row.addWidget(browse_btn)
        tl.addLayout(row)
        tl.addWidget(self.template_info)

        # -- EQ editor
        self.band_sliders = {hz: DbSlider(BAND_LABELS[hz]) for hz in GRAPHIC_EQ_BANDS_HZ}
        self.level_slider = DbSlider("Level")
        bands = QHBoxLayout()
        for hz in GRAPHIC_EQ_BANDS_HZ:
            bands.addWidget(self.band_sliders[hz])
        bands.addSpacing(16)
        bands.addWidget(self.level_slider)

        self.eq_enabled = QCheckBox("EQ enabled")
        self.eq_enabled.setChecked(True)
        self.hpf_on = QCheckBox("HPF")
        self.hpf_hz = self._spin(20, 500, 80, " Hz")
        self.lpf_on = QCheckBox("LPF")
        self.lpf_hz = self._spin(3000, 20000, 12000, " Hz", step=100)
        self.hpf_on.toggled.connect(self.hpf_hz.setEnabled)
        self.lpf_on.toggled.connect(self.lpf_hz.setEnabled)
        self.hpf_hz.setEnabled(False)
        self.lpf_hz.setEnabled(False)
        self.output_gain = self._spin(-24, 24, 0, " dB", step=0.5, decimals=1)
        flat_btn = QPushButton("Flat")
        flat_btn.clicked.connect(lambda: self.set_profile(ToneProfile.flat()))
        from_tpl_btn = QPushButton("Load from template")
        from_tpl_btn.clicked.connect(self.load_profile_from_template)

        filt = QGridLayout()
        filt.addWidget(self.eq_enabled, 0, 0)
        filt.addWidget(self.hpf_on, 0, 1)
        filt.addWidget(self.hpf_hz, 0, 2)
        filt.addWidget(self.lpf_on, 0, 3)
        filt.addWidget(self.lpf_hz, 0, 4)
        filt.addWidget(flat_btn, 0, 5)
        filt.addWidget(from_tpl_btn, 0, 6)
        filt.addWidget(QLabel("Output gain (not applied yet: unmapped)"), 1, 0, 1, 2)
        filt.addWidget(self.output_gain, 1, 2)
        filt.setColumnStretch(7, 1)

        ebox = QGroupBox("Graphic EQ (dB, post-cab)")
        el = QVBoxLayout(ebox)
        el.addLayout(bands)
        el.addLayout(filt)

        # -- signal chain (Phase 4)
        self.chain = SignalChainWidget()
        self.chain.set_verified_ids(VERIFIED_DYNAMICS_PARAMS, len(DYNAMICS_PARAM_RANGES))
        cbox = QGroupBox("Signal chain")
        QVBoxLayout(cbox).addWidget(self.chain)

        # -- name, safety, actions
        self.name_edit = QLineEdit("ToneMatch EQ")
        self.name_edit.setMaxLength(70)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Preset name:"))
        name_row.addWidget(self.name_edit, 1)

        self.cb_target = QCheckBox("The single open NAM Rack window belongs to my bass track")
        self.cb_transport = QCheckBox("Nothing is recording (only needed if ToneMatch AI cannot read the transport)")
        self.cb_nobackup = QCheckBox("Allow applying even if the current tone cannot be backed up")
        self.cb_read_ui = QCheckBox("After Apply, switch the rack to its EQ page and read the faders back")
        self.cb_read_ui.setChecked(True)
        sbox = QGroupBox("Safety")
        sl = QVBoxLayout(sbox)
        for cb in (self.cb_target, self.cb_transport, self.cb_nobackup, self.cb_read_ui):
            sl.addWidget(cb)

        self.status_label = QLabel()
        self.generate_btn = QPushButton("Generate")
        self.generate_btn.clicked.connect(self.generate)
        self.apply_btn = QPushButton("Apply to OpenStudio")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self.apply)
        self.restore_btn = QPushButton("Restore Previous Tone")
        self.restore_btn.clicked.connect(self.restore)
        actions = QHBoxLayout()
        for b in (self.generate_btn, self.apply_btn, self.restore_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        actions.addWidget(self.status_label)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(800)

        layout = QVBoxLayout(self)
        layout.addWidget(abox)
        layout.addWidget(tbox)
        layout.addWidget(cbox)
        layout.addWidget(ebox)
        layout.addLayout(name_row)
        layout.addWidget(sbox)
        layout.addLayout(actions)
        layout.addWidget(self.log_view, 1)
        self._set_status(ConnectionStatus.DISCONNECTED, "Idle")
        self.reload_templates()
        self.refresh_sample()
        self._mode_changed()

    # ------------------------------------------------------------ analysis
    def refresh_sample(self) -> None:
        """Re-read the dry-bass choice made on the My Equipment page, and separation status."""
        sample = get_user_sample(self.paths)
        if sample:
            self.sample_label.setText(f"{sample.name}  (set on My Equipment)")
        else:
            self.sample_label.setText(f"<b>{STANDIN_LABEL}</b>. Results are an absolute guess; record or import "
                                      "your own on My Equipment.")
        ok, msg = separation_status(self.paths)
        self.sep_label.setText(msg if ok else f"⚠ {msg}")

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.refresh_sample()
        super().showEvent(event)

    def choose_song(self) -> None:
        exts = " ".join(f"*{e}" for e in SUPPORTED_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "Choose a song you own", "", f"Audio ({exts})")
        if path:
            self.song_path = Path(path)
            self.song_label.setText(self.song_path.name)

    def mode(self) -> str:
        return self.mode_combo.currentData()

    def _mode_changed(self) -> None:
        mode = self.mode()
        self.mode_help.setText(MODE_HELP[mode])
        for w in self._song_widgets:
            w.setEnabled(mode != "title")
        if mode != "title":
            self.start_s.setEnabled(not self.entire_song.isChecked())
            self.end_s.setEnabled(not self.entire_song.isChecked())
        for w in (self.artist_edit, self.title_edit, self.genre_edit):
            w.setEnabled(mode != "audio")
        self.analyze_btn.setText("Suggest" if mode == "title" else "Analyze")

    def _analyze_job(self, mode: str, song: Path | None, start, end, sample, intensity, artist, title, genre,
                     allow_drive, progress):
        library = CaptureLibrary(self.paths.root)
        try:
            if mode == "title":
                progress(0.5, "Looking up gear…")
                return suggest_title(artist, title, genre, library=library)
            outcome = run_analysis(song, self.paths, start_s=start, end_s=end, user_sample=sample,
                                   intensity=intensity, progress=progress, allow_drive=allow_drive)
            if mode == "audio":
                return suggest_audio(outcome, library=library)
            return suggest_hybrid(outcome, artist, title, genre, library=library)
        except (AudioLoadError, AnalysisError) as exc:
            return str(exc)

    def analyze(self) -> None:
        if self._busy:
            return
        mode = self.mode()
        artist, title, genre = (self.artist_edit.text().strip(), self.title_edit.text().strip(),
                                self.genre_edit.text().strip())
        if mode != "title" and not self.song_path:
            self._log("Choose a song first.")
            return
        if mode == "title" and not (artist or genre):
            self._log("Enter an artist (or at least a genre) first.")
            return
        start = None if self.entire_song.isChecked() else self.start_s.value()
        end = None if self.entire_song.isChecked() else self.end_s.value()
        self._set_busy(True)
        self.progress.setValue(0)
        if mode == "title":
            self._log(f"Title + Artist suggestion for '{artist or '?'}'{f' – {title}' if title else ''} "
                      "(no audio is analysed)…")
        else:
            self._log(f"{MODE_LABELS[mode]}: analysing '{self.song_path.name}' "
                      f"({'entire song' if start is None else f'{start:g}-{end:g} s'}), "
                      f"intensity {self.intensity.value()} %…")
        worker = Worker(self._analyze_job, mode, self.song_path, start, end, get_user_sample(self.paths),
                        self.intensity.value() / 100, artist, title, genre, self.allow_drive.isChecked(),
                        with_progress=True)
        worker.signals.progress.connect(self._on_progress)
        worker.signals.finished.connect(self._on_analyzed)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def _on_progress(self, frac: float, msg: str) -> None:
        self.progress.setValue(int(frac * 100))
        self.progress_msg.setText(msg)

    def _on_analyzed(self, result: ToneSuggestion | str) -> None:
        self._set_busy(False)
        if isinstance(result, str):
            self.progress_msg.setText("Failed")
            self._log(f"Suggestion failed: {result}")
            return
        self.progress.setValue(100)
        self.suggestion = result
        self.editing_id = None
        self.progress_msg.setText(f"Done · confidence {result.confidence}")
        self.set_profile(result.profile)
        cap = result.capture
        if cap is not None:
            if cap.good:
                amp = f"Suggested: {cap.item.label()}"
            elif cap.item is not None:
                amp = f"Closest: {cap.item.label()} (not a real match)"
            else:
                amp = "No matching capture: template's amp kept"
            self.chain.set_capture_text(amp + "\n(load it in the rack yourself)")
        if result.audio is not None:
            for line in result.audio.report_lines():
                self._log(line)
        for line in result.lines():
            self._log(line)
        self._log("The chain and EQ now show the suggestion. Adjust them if you like, then Generate or Apply.")
        self.refresh_sample()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _spin(lo: float, hi: float, value: float, suffix: str, step: float = 1, decimals: int = 0) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setSingleStep(step)
        s.setValue(value)
        s.setSuffix(suffix)
        return s

    def _log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _set_status(self, status: ConnectionStatus, text: str | None = None) -> None:
        color = STATUS_COLORS.get(status, "#8A7B70")
        self.status_label.setText(text or status.value)
        self.status_label.setStyleSheet(f"background:{color}; color:#140B05; font-weight:700; padding:3px 12px; border-radius:10px;")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for b in (self.generate_btn, self.apply_btn, self.restore_btn, self.analyze_btn, self.preview_eq_btn):
            b.setEnabled(not busy)
        self.preview_song_btn.setEnabled(not busy and self.mode() != "title")

    def template_path(self) -> Path | None:
        data = self.template_combo.currentData()
        return Path(data) if data else None

    # ------------------------------------------------------------ profile <-> widgets
    def profile(self) -> ToneProfile:
        return ToneProfile(
            graphic_eq={hz: s.value() for hz, s in self.band_sliders.items()},
            hpf_hz=self.hpf_hz.value() if self.hpf_on.isChecked() else None,
            lpf_hz=self.lpf_hz.value() if self.lpf_on.isChecked() else None,
            level_db=self.level_slider.value(),
            eq_enabled=self.eq_enabled.isChecked(),
            output_gain_db=self.output_gain.value(),
            compressor=self.chain.compressor(),
            drive=self.chain.drive(),
        )

    def set_profile(self, p: ToneProfile) -> None:
        self.chain.set_values(p.compressor, p.drive)
        for hz, gain in p.graphic_eq.items():
            self.band_sliders[hz].set_value(gain)
        self.level_slider.set_value(p.level_db)
        self.eq_enabled.setChecked(p.eq_enabled)
        self.hpf_on.setChecked(p.hpf_hz is not None)
        if p.hpf_hz is not None:
            self.hpf_hz.setValue(p.hpf_hz)
        self.lpf_on.setChecked(p.lpf_hz is not None)
        if p.lpf_hz is not None:
            self.lpf_hz.setValue(p.lpf_hz)
        self.output_gain.setValue(p.output_gain_db)

    def load_profile_from_template(self) -> None:
        path = self.template_path()
        if not path:
            return
        try:
            tree = load_preset(path).tree
        except PresetFormatError as exc:
            self._log(f"Template not readable: {exc}")
            return
        if tree is None:
            self._log("This template has no readable EQ values.")
            return
        from integrations.openstudio_preset import GRAPHIC_EQ_BANDS_HZ as IDS

        def num(pid: str, default: float) -> float:
            v = tree.get(pid, default)
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default

        hpf, lpf = num("eqHPFHz", 0.0), num("eqLPFHz", 24000.0)
        try:
            self.set_profile(ToneProfile(
                graphic_eq={hz: num(pid, 0.0) for hz, pid in IDS.items()},
                hpf_hz=hpf if hpf >= 20 else None,
                lpf_hz=lpf if lpf <= 20000 else None,
                level_db=num("eqLevelDb", 0.0),
                eq_enabled=num("eqEnabled", 0.0) >= 0.5,
            ))
            self._log(f"Loaded the EQ settings of '{path.stem}'.")
        except ValueError as exc:
            self._log(f"Template EQ values are outside the editor's ranges: {exc}")

    # ------------------------------------------------------------ templates
    def reload_templates(self) -> None:
        current = self.template_path()
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        for directory in self.bridge.library_dirs():
            if not directory.is_dir():
                continue
            for p in sorted(directory.glob("*.ospreset"), key=lambda x: x.stem.casefold()):
                if p.stem.startswith(("ToneMatch Restore", "ToneMatch Backup")):
                    continue
                self.template_combo.addItem(p.stem, str(p))
        if self.template_combo.count() == 0:
            self.template_combo.addItem("(no presets in OpenStudio's NAM Rack library)", None)
        if current:
            idx = self.template_combo.findData(str(current))
            if idx >= 0:
                self.template_combo.setCurrentIndex(idx)
        self.template_combo.blockSignals(False)
        self._template_changed()

    def browse_template(self) -> None:
        start = next((str(d) for d in self.bridge.library_dirs() if d.is_dir()), "")
        path, _ = QFileDialog.getOpenFileName(self, "Choose a NAM Rack template preset", start, "OpenStudio preset (*.ospreset)")
        if not path:
            return
        idx = self.template_combo.findData(path)
        if idx < 0:
            self.template_combo.addItem(Path(path).stem + " (file)", path)
            idx = self.template_combo.count() - 1
        self.template_combo.setCurrentIndex(idx)

    def _template_changed(self) -> None:
        self.generated = None
        path = self.template_path()
        if not path:
            self.template_info.setText("Save a bass tone in the NAM Rack's Preset Library, then press Refresh list.")
            return
        try:
            lp = load_preset(path)
        except PresetFormatError as exc:
            self.template_info.setText(f"<b>Not usable:</b> {exc}")
            return
        lines = [
            f"Form: {lp.form.value} · DSP version {lp.dsp_version} · profile <b>{lp.instrument_profile}</b> · "
            f"{'editable' if lp.is_editable else '<b>not editable</b>'}"
        ]
        for ref in lp.asset_references():
            lines.append(f"{ref.role}: {ref.path} {'✔' if ref.exists else '<b>missing</b>'}")
        lines += [f"⚠ {w}" for w in lp.warnings]
        self.template_info.setText("<br>".join(lines))

    # ------------------------------------------------------------ actions
    def _generate_job(self, template: Path, profile: ToneProfile, name: str) -> GeneratedPreset:
        loaded = load_preset(template)
        gen = generate_from_template(profile, loaded, name,
                                     allow_unverified_dynamics=self._allow_unverified)
        gen.save(self.paths.presets)
        gen.record_id = self._record(gen, template, profile, name)
        return gen

    def _record(self, gen: GeneratedPreset, template: Path, profile: ToneProfile, name: str) -> int:
        """Store every generated preset in ToneMatch AI's preset library."""
        m = self._job_meta
        db = PresetDatabase(self.paths.root)  # own connection: this runs on a worker thread
        fields = dict(name=name, profile_json=profile.model_dump_json(), file_path=str(gen.path),
                      template_path=str(template))
        if m.get("editing_id") is not None:
            try:
                old = db.get(m["editing_id"]).file_path
                rec = db.update(m["editing_id"], **fields)
                # The record now points at the new file; drop ToneMatch's own superseded file.
                if old and old != rec.file_path and is_own_preset_file(Path(old), self.paths.root):
                    Path(old).unlink(missing_ok=True)
                return rec.id
            except KeyError:
                pass
        return db.add(**fields, song=m.get("song", ""), artist=m.get("artist", ""),
                      equipment_profile=m.get("profile", ""), analysis_method=m.get("method", "manual EQ"),
                      mode=m.get("mode", "manual"), sources=m.get("sources", []),
                      confidence=m.get("confidence", ""), tags=m.get("tags", [])).id

    def _capture_meta(self) -> None:
        """Read everything the worker needs on the GUI thread."""
        s = self.suggestion
        song = self.title_edit.text().strip() or (self.song_path.stem if self.song_path and s and s.mode != "title"
                                                  else "")
        self._job_meta = {
            "editing_id": self.editing_id,
            "song": song,
            "artist": self.artist_edit.text().strip(),
            "profile": EquipmentProfiles(self.paths).active,
            "method": s.analysis_method if s else "manual EQ",
            "mode": s.mode if s else "manual",
            "sources": s.sources if s else [],
            "confidence": s.confidence if s else "n/a (manual)",
            "tags": [t for t in (self.genre_edit.text().strip(),) if t],
        }

    def load_record(self, rec: PresetRecord) -> None:
        """Reopen a library preset for editing (Preset Library > Edit tone)."""
        try:
            self.set_profile(rec.profile())
        except ValueError as exc:
            self._log(f"Could not load '{rec.name}': {exc}")
            return
        self.name_edit.setText(rec.name)
        self.artist_edit.setText(rec.artist)
        self.title_edit.setText(rec.song)
        if rec.template_path:
            idx = self.template_combo.findData(rec.template_path)
            if idx < 0 and Path(rec.template_path).is_file():
                self.template_combo.addItem(Path(rec.template_path).stem + " (file)", rec.template_path)
                idx = self.template_combo.count() - 1
            if idx >= 0:
                self.template_combo.setCurrentIndex(idx)
            else:
                self._log(f"Template {rec.template_path} is no longer available; choose another one.")
        self.suggestion = None
        self.editing_id = rec.id
        self._log(f"Editing '{rec.name}' from the Preset Library. Generate or Apply saves the changes to it.")

    def _inputs(self) -> tuple[Path, ToneProfile, str] | None:
        template = self.template_path()
        if not template:
            self._set_status(ConnectionStatus.ERROR, "Choose a template")
            self._log("Choose a template preset first.")
            return None
        try:
            profile = self.profile()
        except ValueError as exc:
            self._log(f"Invalid EQ settings: {exc}")
            return None
        try:
            self._template = load_preset(template)
        except PresetFormatError as exc:
            self._set_status(ConnectionStatus.ERROR, "Template not usable")
            self._log(f"Template not usable: {exc}")
            return None
        profile, limited = limit_to_template(profile, self._template)
        if limited:
            self.set_profile(profile)  # show the lowered values
            for note in limited:
                self._log(f"Note: {note}")
        name = sanitize_preset_name(self.name_edit.text()) or "ToneMatch EQ"
        self._allow_unverified = self.chain.allow_unverified.isChecked()  # read on the GUI thread
        self._capture_meta()
        return template, profile, name

    def generate(self) -> None:
        if self._busy or not (inputs := self._inputs()):
            return
        self._set_busy(True)
        self._log(f"Generating from '{inputs[0].stem}': {inputs[1].describe()}")
        worker = Worker(self._generate_job, *inputs)
        worker.signals.finished.connect(self._on_generated)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def _on_generated(self, gen: GeneratedPreset) -> None:
        self._set_busy(False)
        self.generated = gen
        self._set_status(ConnectionStatus.CONNECTED, "Generated")
        self.editing_id = getattr(gen, "record_id", self.editing_id)
        self._log(f"Generated {gen.path} (saved in the Preset Library)")
        for line in gen.summary_lines():
            self._log(line)

    def _options(self) -> ApplyOptions:
        return ApplyOptions(
            target_confirmed_by_user=self.cb_target.isChecked(),
            transport_confirmed_safe=self.cb_transport.isChecked(),
            allow_without_backup=self.cb_nobackup.isChecked(),
            read_eq_from_ui=self.cb_read_ui.isChecked(),
            step_timeout_s=float(self.settings.get("step_timeout_s")),
            import_timeout_s=float(self.settings.get("import_timeout_s")),
        )

    def _apply_job(self, template: Path, profile: ToneProfile, name: str, options: ApplyOptions):
        gen = self._generate_job(template, profile, name)
        result = self.bridge.apply_preset(gen.path, options, display_stem=name, expected_values=gen.requested)
        if result.preset_name:
            PresetDatabase(self.paths.root).mark_applied(gen.record_id, result.preset_name, result.status.value)
        return gen, result

    def apply(self) -> None:
        if self._busy or not (inputs := self._inputs()):
            return
        lines = noise_check(inputs[1], self._template).lines()
        self._log("Noise check: " + "; ".join(lines))
        if QMessageBox.question(self, "Noise check", "\n".join(lines) + "\n\nApply this tone to OpenStudio?",
                                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes) != QMessageBox.Yes:
            self._log("Apply cancelled. Nothing was changed in OpenStudio.")
            return
        self._set_busy(True)
        self._set_status(ConnectionStatus.APPLYING)
        self._log(f"Generating and applying: {inputs[1].describe()}")
        worker = Worker(self._apply_job, *inputs, self._options())
        worker.signals.finished.connect(self._on_applied)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def _on_applied(self, payload: tuple[GeneratedPreset, ApplyResult]) -> None:
        gen, result = payload
        self.generated = gen
        self.editing_id = getattr(gen, "record_id", self.editing_id)
        for line in gen.summary_lines():
            self._log(line)
        self._show_result(result)

    def restore(self) -> None:
        if self._busy:
            return
        entry, skipped = self.bridge.next_restore()
        for s in skipped:
            self._log(f"⚠ {s}")
        if entry is None:
            self._set_status(ConnectionStatus.ERROR, "No backup")
            self._log("No valid backup exists, so there is no earlier tone to restore.")
            return
        if QMessageBox.question(self, "Restore previous tone",
                                f"Go back to {entry.describe()}?\n\nEach Restore steps back one Apply. "
                                f"{self.bridge.history.depth() - 1} older tone(s) remain after this one.") \
                != QMessageBox.Yes:
            return
        self._set_busy(True)
        self._set_status(ConnectionStatus.APPLYING, "Restoring")
        self._log("Restoring previous tone…")
        worker = Worker(self.bridge.restore_previous, self._options())
        worker.signals.finished.connect(self._show_result)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def _show_result(self, result: ApplyResult) -> None:
        self._set_busy(False)
        for step in result.steps:
            self._log(f"  • {step}")
        for warning in result.warnings:
            self._log(f"  ⚠ {warning}")
        self._set_status(result.status)
        self._log(f"{result.status.value}: {result.message}")
        win = self.window()
        win.raise_()
        win.activateWindow()

    # ------------------------------------------------------------ previews
    def preview_song(self) -> None:
        if not self.song_path:
            self.player.label.setText("Choose a song first.")
            return
        start = None if self.entire_song.isChecked() else self.start_s.value()
        end = None if self.entire_song.isChecked() else min(self.end_s.value(), (start or 0) + 60)
        out = self.paths.analysis / "preview_section.wav"
        self.player.stop()
        self.player.label.setText("Preparing the song section…")
        w = Worker(self._render_job, render_section, self.song_path, start, end, out)
        w.signals.finished.connect(lambda r: self._play_rendered(r, f"Song section ({self.song_path.name}), "
                                                                     "the original audio"))
        w.signals.failed.connect(self._on_crash)
        self.pool.start(w)

    def preview_eq(self) -> None:
        sample = get_user_sample(self.paths)
        if sample is None:
            self.player.label.setText("Record or import your dry bass on My Equipment first (the EQ-only preview "
                                      "plays your own sample, not the stand-in).")
            return
        try:
            profile = self.profile()
        except ValueError as exc:
            self._log(f"Invalid EQ settings: {exc}")
            return
        out = self.paths.analysis / "preview_eq.wav"
        self.player.stop()
        self.player.label.setText("Rendering the EQ-only preview…")
        w = Worker(self._render_job, render_preview, sample, profile, out)
        w.signals.finished.connect(lambda r: self._play_rendered(r, f"{PREVIEW_LABEL} ({sample.name})"))
        w.signals.failed.connect(self._on_crash)
        self.pool.start(w)

    @staticmethod
    def _render_job(fn, *args):
        try:
            return fn(*args)
        except (AudioLoadError, OSError, ValueError) as exc:
            return str(exc)

    def _play_rendered(self, result, label: str) -> None:
        if isinstance(result, str):
            self.player.label.setText(f"⚠ Preview failed: {result}")
            return
        self.player.play(result, label)

    def _on_crash(self, tb: str) -> None:
        self._set_busy(False)
        self._set_status(ConnectionStatus.ERROR)
        self._log(tb)
