"""Main window: navigation, pages, a shared connection-status bar and the first-run flow."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.app_paths import AppPaths
from core.settings import Settings
from integrations.openstudio_bridge import ConnectionReport, ConnectionStatus, OpenStudioBridge
from ui.connection_panel import STATUS_COLORS, ConnectionPanel
from ui.connection_wizard import ConnectionWizard
from ui.equipment_panel import EquipmentPanel
from ui.preset_library_panel import PresetLibraryPanel
from ui.settings_panel import SettingsPanel
from ui.theme import HeaderBanner, PatternBackground
from ui.theme import load_stylesheet as _load_themed
from ui.tone_generator_panel import ToneGeneratorPanel
from ui.workers import Worker

SECTIONS = ["Tone Generator", "My Equipment", "Preset Library", "OpenStudio Connection", "Settings"]


class _StatusRelay(QObject):
    """Carries bridge status callbacks (worker threads) to the GUI thread."""
    changed = Signal(object, str)


def _scroll(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(w)
    return s


class MainWindow(QMainWindow):
    def __init__(self, paths: AppPaths) -> None:
        super().__init__()
        self.setWindowTitle("ToneMatch AI")
        self.resize(1280, 820)
        self.paths = paths
        self.settings = Settings(paths)
        self.relay = _StatusRelay()
        self.relay.changed.connect(self.show_status)
        self.bridge = OpenStudioBridge(paths, on_status=lambda s, m: self.relay.changed.emit(s, m))

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.addItems(SECTIONS)
        self.nav.setFixedWidth(205)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        self.stack.setObjectName("pages")

        self.tone_generator = ToneGeneratorPanel(self.bridge, paths)
        self.equipment = EquipmentPanel(paths)
        self.library = PresetLibraryPanel(paths, self.bridge.library_dirs)
        self.library.edit_requested.connect(self.edit_from_library)
        self.library.apply_requested.connect(self.apply_from_library)
        self.connection = ConnectionPanel(self.bridge)
        self.connection.open_wizard.connect(self.show_wizard)
        self.connection.status_changed.connect(self.show_status)
        self.settings_page = SettingsPanel(paths)
        pages = {
            "Tone Generator": _scroll(self.tone_generator),
            "My Equipment": _scroll(self.equipment),
            "Preset Library": self.library,
            "OpenStudio Connection": self.connection,
            "Settings": _scroll(self.settings_page),
        }
        for name in SECTIONS:
            self.stack.addWidget(pages[name])
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        # Screen readers select an item without making it the current row.
        self.nav.itemSelectionChanged.connect(self._nav_selected)
        self.nav.setCurrentRow(SECTIONS.index("Tone Generator"))

        # shared status bar: the same 8 connection statuses on every page
        self.status_badge = QLabel()
        self.status_badge.setObjectName("statusBadge")
        self.status_text = QLabel()
        self.status_text.setWordWrap(True)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        bar.setSpacing(10)
        caption = QLabel("OpenStudio")
        caption.setObjectName("statusCaption")
        bar.addWidget(caption)
        bar.addWidget(self.status_badge)
        bar.addWidget(self.status_text, 1)
        barw = QWidget()
        barw.setObjectName("statusBar")
        barw.setLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(10)
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        central = PatternBackground()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(10)
        outer.addWidget(HeaderBanner())
        outer.addLayout(body, 1)
        outer.addWidget(barw)
        self.setCentralWidget(central)
        self.show_status(ConnectionStatus.CONNECTING, "Looking for OpenStudio…")
        QTimer.singleShot(300, self.first_run_check)

    def _nav_selected(self) -> None:
        rows = self.nav.selectedIndexes()
        if rows:
            self.nav.setCurrentRow(rows[0].row())

    # ---------------------------------------------------------------- status
    def show_status(self, status: ConnectionStatus, message: str) -> None:
        color = STATUS_COLORS.get(status, "#8A7B70")
        self.status_badge.setText(status.value)
        self.status_badge.setStyleSheet(f"background:{color}; color:#140B05; font-weight:700; padding:3px 12px; "
                                        "border-radius:10px;")
        if message:
            self.status_text.setText(message)

    # ---------------------------------------------------------------- first run / version change
    def first_run_check(self) -> None:
        w = Worker(self.bridge.check_connection)
        w.signals.finished.connect(self._on_first_report)
        w.signals.failed.connect(lambda tb: self.show_status(ConnectionStatus.ERROR, "Connection check failed."))
        QThreadPool.globalInstance().start(w)

    def _on_first_report(self, report: ConnectionReport) -> None:
        self.show_status(report.status, report.message)
        self.connection.set_status(report.status, report.message)
        first = not self.settings.get("first_run_done")
        version = report.process.version if report.process else None
        last = self.settings.get("last_openstudio_version")
        changed = bool(version and last and version != last)
        if version:
            self.settings.set("last_openstudio_version", version)
        if first:
            self.settings.set("first_run_done", True)
            text = ("Welcome to ToneMatch AI.\n\n"
                    "1. Install and start OpenStudio, open your project and the NAM Rack on your bass track.\n"
                    "2. Run the Connection Wizard once so ToneMatch AI can confirm the rack's controls.\n"
                    "3. Load a bass amp capture (.nam, for example from tone3000.com) in the NAM Rack and save it as a "
                    "preset. That preset is your template.\n"
                    "4. On My Equipment, record or import 20-30 s of your dry bass.\n"
                    "5. On Tone Generator, pick a template preset and a song or artist.\n\n")
            if report.install is not None and not report.install.installed and not report.process:
                text += "OpenStudio was not found on this PC. Install it first, then reopen ToneMatch AI."
                QMessageBox.information(self, "Welcome", text)
                return
            if report.status is ConnectionStatus.CALIBRATION_REQUIRED:
                if QMessageBox.question(self, "Welcome", text + "Run the Connection Wizard now?") == QMessageBox.Yes:
                    self.show_wizard()
                return
            QMessageBox.information(self, "Welcome", text + f"Status: {report.status.value}. {report.message}")
            return
        if changed:
            msg = (f"OpenStudio was updated from {last} to {version}. ToneMatch AI must re-check the NAM Rack "
                   "controls before it applies tones again.")
            if report.status is ConnectionStatus.CALIBRATION_REQUIRED:
                if QMessageBox.question(self, "OpenStudio updated", msg + "\n\nRun the Connection Wizard now?") \
                        == QMessageBox.Yes:
                    self.show_wizard()
            else:
                QMessageBox.information(self, "OpenStudio updated", msg)

    def show_wizard(self) -> None:
        ConnectionWizard(self.paths, self).exec()
        self.connection.refresh()

    # ---------------------------------------------------------------- library <-> generator
    def edit_from_library(self, rec) -> None:
        self.tone_generator.load_record(rec)
        self.nav.setCurrentRow(SECTIONS.index("Tone Generator"))

    def apply_from_library(self, rec) -> None:
        self.tone_generator.load_record(rec)
        self.nav.setCurrentRow(SECTIONS.index("Tone Generator"))
        tg = self.tone_generator
        if not tg.cb_target.isChecked():
            tg._log("Switch on the safety switch (the open NAM Rack belongs to your bass track), then press Apply.")
            return
        tg.apply()


def load_stylesheet() -> str:
    return _load_themed(Path(__file__).with_name("styles.qss"))
