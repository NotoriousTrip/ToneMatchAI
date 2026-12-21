"""OpenStudio Connection screen (Phase 1).

Lets the user pick an existing ``.ospreset``, see what ToneMatch AI found in
it, and apply it to the open NAM Rack, or restore the previous tone.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from integrations.openstudio_bridge import (
    ApplyOptions,
    ApplyResult,
    ConnectionReport,
    ConnectionStatus,
    OpenStudioBridge,
)
from integrations.openstudio_preset import PresetFormatError, load_preset
from ui.workers import Worker

STATUS_COLORS = {
    ConnectionStatus.CONNECTED: "#3DBB5C",
    ConnectionStatus.DISCONNECTED: "#8A7B70",
    ConnectionStatus.CONNECTING: "#FFB46B",
    ConnectionStatus.CALIBRATION_REQUIRED: "#FFB46B",
    ConnectionStatus.APPLYING: "#FF9A3C",
    ConnectionStatus.APPLIED: "#3DBB5C",
    ConnectionStatus.VERIFICATION_REQUIRED: "#FFB46B",
    ConnectionStatus.ERROR: "#FF5A4A",
}


def _timeouts(bridge: OpenStudioBridge) -> dict:
    from core.settings import Settings

    s = Settings(bridge.paths)
    return {"step_timeout_s": float(s.get("step_timeout_s")), "import_timeout_s": float(s.get("import_timeout_s"))}


class ConnectionPanel(QWidget):
    status_changed = Signal(object, str)
    open_wizard = Signal()

    def __init__(self, bridge: OpenStudioBridge, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self.pool = QThreadPool.globalInstance()
        self.preset_path: Path | None = None
        self._busy = False

        self.status_label = QLabel()
        self.status_label.setObjectName("statusPill")
        self.detail_label = QLabel("Press Refresh to look for OpenStudio.")
        self.detail_label.setWordWrap(True)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        wizard = QPushButton("Connection Wizard…")
        wizard.clicked.connect(self.open_wizard.emit)

        top = QHBoxLayout()
        top.addWidget(QLabel("OpenStudio:"))
        top.addWidget(self.status_label)
        top.addStretch(1)
        top.addWidget(refresh)
        top.addWidget(wizard)

        # preset chooser
        choose = QPushButton("Choose .ospreset…")
        choose.clicked.connect(self.choose_preset)
        self.preset_info = QLabel("No preset selected.")
        self.preset_info.setWordWrap(True)
        self.preset_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        preset_box = QGroupBox("Preset to apply")
        pv = QVBoxLayout(preset_box)
        pv.addWidget(choose, alignment=Qt.AlignLeft)
        pv.addWidget(self.preset_info)

        # safety confirmations
        self.cb_target = QCheckBox("The single open NAM Rack window belongs to my bass track")
        self.cb_transport = QCheckBox("Nothing is recording (only needed if ToneMatch AI cannot read the transport)")
        self.cb_nobackup = QCheckBox("Allow applying even if the current tone cannot be backed up")
        safety = QGroupBox("Safety")
        sv = QVBoxLayout(safety)
        for cb in (self.cb_target, self.cb_transport, self.cb_nobackup):
            sv.addWidget(cb)

        self.apply_btn = QPushButton("Apply to OpenStudio")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self.apply)
        self.restore_btn = QPushButton("Restore Previous Tone")
        self.restore_btn.clicked.connect(self.restore)
        actions = QHBoxLayout()
        actions.addWidget(self.apply_btn)
        actions.addWidget(self.restore_btn)
        actions.addStretch(1)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.detail_label)
        layout.addWidget(preset_box)
        layout.addWidget(safety)
        layout.addLayout(actions)
        layout.addWidget(QLabel("Activity"))
        layout.addWidget(self.log_view, 1)
        self.set_status(ConnectionStatus.DISCONNECTED, "")

    # ---------------------------------------------------------------- state
    def set_status(self, status: ConnectionStatus, message: str) -> None:
        color = STATUS_COLORS.get(status, "#8A7B70")
        self.status_label.setText(status.value)
        self.status_label.setStyleSheet(f"background:{color}; color:#140B05; font-weight:700; padding:3px 12px; border-radius:10px;")
        if message:
            self.detail_label.setText(message)
        self.status_changed.emit(status, message)

    def _log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.apply_btn.setEnabled(not busy)
        self.restore_btn.setEnabled(not busy)

    def _options(self) -> ApplyOptions:
        return ApplyOptions(
            target_confirmed_by_user=self.cb_target.isChecked(),
            transport_confirmed_safe=self.cb_transport.isChecked(),
            allow_without_backup=self.cb_nobackup.isChecked(),
            **_timeouts(self.bridge),
        )

    # ---------------------------------------------------------------- actions
    def refresh(self) -> None:
        self.set_status(ConnectionStatus.CONNECTING, "Looking for OpenStudio…")
        worker = Worker(self.bridge.check_connection)
        worker.signals.finished.connect(self._on_report)
        worker.signals.failed.connect(lambda tb: (self.set_status(ConnectionStatus.ERROR, "Connection check failed."), self._log(tb)))
        self.pool.start(worker)

    def _on_report(self, report: ConnectionReport) -> None:
        self.set_status(report.status, report.message)
        if report.process:
            self._log(f"OpenStudio pid {report.process.pid}, version {report.process.version}, "
                      f"racks open: {report.rack_count}, transport: {report.transport}")

    def choose_preset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose an OpenStudio NAM Rack preset", "", "OpenStudio preset (*.ospreset)")
        if not path:
            return
        try:
            loaded = load_preset(path)
        except PresetFormatError as exc:
            self.preset_path = None
            self.preset_info.setText(f"<b>Not usable:</b> {exc}")
            return
        self.preset_path = Path(path)
        lines = [
            f"<b>{loaded.preset_name}</b>",
            f"Form: {loaded.form.value}",
            f"DSP version: {loaded.dsp_version}, profile: {loaded.instrument_profile}",
        ]
        for ref in loaded.asset_references():
            lines.append(f"{ref.role}: {ref.path} {'✔' if ref.exists else '<b>missing</b>'}")
        lines += [f"⚠ {w}" for w in loaded.warnings]
        self.preset_info.setText("<br>".join(lines))

    def apply(self) -> None:
        if self._busy:
            return
        if not self.preset_path:
            self.set_status(ConnectionStatus.ERROR, "Choose a preset first.")
            return
        self._set_busy(True)
        self._log(f"Applying {self.preset_path.name}…")
        worker = Worker(self.bridge.apply_preset, self.preset_path, self._options())
        worker.signals.finished.connect(self._on_result)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def restore(self) -> None:
        if self._busy:
            return
        from PySide6.QtWidgets import QMessageBox

        entry, skipped = self.bridge.next_restore()
        for s in skipped:
            self._log(f"⚠ {s}")
        if entry is None:
            self.set_status(ConnectionStatus.ERROR, "No valid backup exists, so there is no earlier tone to restore.")
            return
        if QMessageBox.question(self, "Restore previous tone", f"Go back to {entry.describe()}?\n\n"
                                "Each Restore steps back one Apply.") != QMessageBox.Yes:
            return
        self._set_busy(True)
        self._log(f"Restoring {entry.describe()}…")
        worker = Worker(self.bridge.restore_previous, self._options())
        worker.signals.finished.connect(self._on_result)
        worker.signals.failed.connect(self._on_crash)
        self.pool.start(worker)

    def _on_result(self, result: ApplyResult) -> None:
        self._set_busy(False)
        for step in result.steps:
            self._log(f"  • {step}")
        for warning in result.warnings:
            self._log(f"  ⚠ {warning}")
        self.set_status(result.status, result.message)
        self._log(f"{result.status.value}: {result.message}")
        win = self.window()
        win.raise_()
        win.activateWindow()  # return focus to ToneMatch AI

    def _on_crash(self, tb: str) -> None:
        self._set_busy(False)
        self.set_status(ConnectionStatus.ERROR, "Unexpected error; nothing further was clicked.")
        self._log(tb)
