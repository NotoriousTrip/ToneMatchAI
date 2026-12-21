"""First-time connection wizard: confirms UI Automation selectors."""
from __future__ import annotations

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from core.app_paths import AppPaths
from integrations.openstudio_bridge import calibrate
from ui.workers import Worker

INSTRUCTIONS = """<ol>
<li>Start OpenStudio and open (or create) a project with your bass track.</li>
<li>On the bass track click <b>FX</b> and open the <b>OpenStudio NAM Rack</b> editor window.
    Close any other NAM Rack windows.</li>
<li>Stop playback and recording.</li>
<li>Press <b>Run checks</b>. ToneMatch AI will open the Preset Library, open the Import file
    dialog and then <b>cancel</b> it. Nothing is imported, saved or changed.</li>
</ol>
<p><b>No amp sound yet?</b> You need a bass amp capture (a .nam file); none is included. Download one in your web
browser from tone3000.com, choose it on the NAM Rack's AMP page with <b>Choose Local .nam…</b>, then save the rack as
a preset. That preset is your template. Signing in to TONE3000 inside OpenStudio may not work.</p>"""


class ConnectionWizard(QDialog):
    def __init__(self, paths: AppPaths, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("OpenStudio Connection Wizard")
        self.resize(640, 480)
        self.paths = paths
        text = QLabel(INSTRUCTIONS)
        text.setWordWrap(True)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.run_btn = QPushButton("Run checks")
        self.run_btn.clicked.connect(self.run_checks)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.run_btn)
        layout.addWidget(self.output, 1)
        layout.addWidget(close)

    def run_checks(self) -> None:
        self.run_btn.setEnabled(False)
        self.output.appendPlainText("Running…")
        worker = Worker(calibrate, self.paths)
        worker.signals.finished.connect(self._done)
        worker.signals.failed.connect(lambda tb: (self.output.appendPlainText(tb), self.run_btn.setEnabled(True)))
        QThreadPool.globalInstance().start(worker)

    def _done(self, steps) -> None:
        for step in steps:
            self.output.appendPlainText(f"{'PASS' if step.ok else 'FAIL'}  {step.key}: {step.detail}")
        self.run_btn.setEnabled(True)
