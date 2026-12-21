"""Settings page: defaults, timeouts, data folder, separation model, logs."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QThreadPool, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.app_paths import AppPaths
from core.settings import LIMITS, Settings, set_data_root
from core.stem_separator import separation_status, setup_label, setup_separation
from ui.workers import Worker


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class SettingsPanel(QWidget):
    def __init__(self, paths: AppPaths, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.paths = paths
        self.settings = Settings(paths)

        self.spins: dict[str, QSpinBox] = {}
        form = QFormLayout()
        for key, label, suffix in (("matching_intensity_pct", "Default matching intensity", " %"),
                                   ("step_timeout_s", "UI step timeout", " s"),
                                   ("import_timeout_s", "Import timeout", " s")):
            s = QSpinBox()
            lo, hi = LIMITS[key]
            s.setRange(lo, hi)
            s.setSuffix(suffix)
            s.setValue(int(self.settings.get(key)))
            self.spins[key] = s
            form.addRow(label, s)
        save = QPushButton("Save settings")
        save.clicked.connect(self.save)
        self.msg = QLabel("")
        gbox = QGroupBox("General")
        gl = QVBoxLayout(gbox)
        gl.addLayout(form)
        row = QHBoxLayout()
        row.addWidget(save)
        row.addWidget(self.msg, 1)
        gl.addLayout(row)

        # data folder
        self.data_label = QLabel(str(paths.root))
        self.data_label.setWordWrap(True)
        open_data = QPushButton("Open data folder")
        open_data.clicked.connect(lambda: open_folder(self.paths.root))
        move = QPushButton("Use another folder…")
        move.clicked.connect(self.choose_data_folder)
        reset = QPushButton("Back to default")
        reset.clicked.connect(lambda: self._set_root(None))
        self.data_msg = QLabel("")
        self.data_msg.setWordWrap(True)
        dbox = QGroupBox("Data folder (presets, captures, backups, analysis cache, models)")
        dl = QVBoxLayout(dbox)
        dl.addWidget(self.data_label)
        r2 = QHBoxLayout()
        for b in (open_data, move, reset):
            r2.addWidget(b)
        r2.addStretch(1)
        dl.addLayout(r2)
        dl.addWidget(self.data_msg)
        if os.environ.get("TONEMATCH_DATA_DIR"):
            move.setEnabled(False)
            reset.setEnabled(False)
            self.data_msg.setText("Set by the TONEMATCH_DATA_DIR environment variable.")

        # model
        self.model_label = QLabel()
        self.model_label.setWordWrap(True)
        self.model_btn = QPushButton()
        self.model_btn.clicked.connect(self.download)
        self.model_progress = QProgressBar()
        self.model_progress.setRange(0, 100)
        self.model_progress.hide()
        mbox = QGroupBox("Bass separation (optional)")
        ml = QVBoxLayout(mbox)
        ml.addWidget(self.model_label)
        r3 = QHBoxLayout()
        r3.addWidget(self.model_btn)
        r3.addWidget(self.model_progress, 1)
        ml.addLayout(r3)

        # logs
        logs = QPushButton("Open log folder")
        logs.clicked.connect(lambda: open_folder(self.paths.logs))
        lbox = QGroupBox("Logs")
        ll = QHBoxLayout(lbox)
        ll.addWidget(QLabel(str(paths.logs)))
        ll.addWidget(logs)
        ll.addStretch(1)

        lay = QVBoxLayout(self)
        for w in (gbox, dbox, mbox, lbox):
            lay.addWidget(w)
        lay.addStretch(1)
        self.refresh_model()

    def showEvent(self, event) -> None:  # noqa: N802
        self.refresh_model()
        super().showEvent(event)

    def save(self) -> None:
        try:
            for key, spin in self.spins.items():
                self.settings.set(key, spin.value())
        except ValueError as exc:
            self.msg.setText(f"⚠ {exc}")
            return
        self.msg.setText("Saved. New values are used from the next analysis / apply.")

    def choose_data_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose ToneMatch AI's data folder", str(self.paths.root))
        if d:
            self._set_root(Path(d))

    def _set_root(self, target: Path | None) -> None:
        try:
            new = set_data_root(target)
        except (OSError, RuntimeError) as exc:
            self.data_msg.setText(f"⚠ {exc}")
            return
        self.data_msg.setText(f"ToneMatch AI will use {new} from the next start. Existing files are not moved; "
                              "copy them there yourself if you want to keep them.")

    def refresh_model(self) -> None:
        ok, msg = separation_status(self.paths)
        self.model_label.setText(msg)
        self.model_btn.setText(setup_label(self.paths))
        self.model_btn.setVisible(not ok)

    def download(self) -> None:
        self.model_btn.setEnabled(False)
        self.model_progress.show()
        w = Worker(setup_separation, self.paths, with_progress=True)
        w.signals.progress.connect(lambda f, m: (self.model_progress.setValue(round(f * 100)),
                                                 self.model_label.setText(m)))
        w.signals.finished.connect(self._downloaded)
        w.signals.failed.connect(lambda tb: self._downloaded(tb.strip().splitlines()[-1]))
        QThreadPool.globalInstance().start(w)

    def _downloaded(self, result) -> None:
        self.model_progress.hide()
        self.model_btn.setEnabled(True)
        if isinstance(result, str):
            self.model_label.setText(f"⚠ Download failed: {result}")
        else:
            self.refresh_model()
