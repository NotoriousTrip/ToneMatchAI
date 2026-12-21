"""My Equipment > Amp captures & cab IRs: import, describe and remove library items."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.capture_manager import AMP_TYPES, CaptureError, CaptureLibrary

COLUMNS = ("Name", "Kind", "Amp type", "Instrument", "Gear", "Tone", "Architecture", "License", "Source")


class CaptureLibraryPanel(QGroupBox):
    def __init__(self, data_root: Path, parent: QWidget | None = None) -> None:
        super().__init__("Amp captures (.nam) and cab IRs", parent)
        self.lib = CaptureLibrary(data_root)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(140)
        self.table.itemSelectionChanged.connect(self._selected)

        self.amp_type = QComboBox()
        self.amp_type.addItems(AMP_TYPES)
        self.instrument = QComboBox()
        self.instrument.addItems(["bass", "guitar", "unknown"])
        self.license = QLineEdit()
        self.license.setPlaceholderText("e.g. MIT, CC BY 4.0")
        self.source = QLineEdit()
        self.source.setPlaceholderText("where it came from (URL)")
        save_btn = QPushButton("Save details")
        save_btn.clicked.connect(self.save_details)
        import_btn = QPushButton("Import .nam / IR…")
        import_btn.clicked.connect(self.import_files)
        remove_btn = QPushButton("Remove from library")
        remove_btn.clicked.connect(self.remove)

        hint = QLabel("Imported files are copied into ToneMatch AI's data folder. ToneMatch AI picks the best capture "
                      "for a suggestion, but you load it in the NAM Rack yourself; it never creates captures from songs.")
        hint.setWordWrap(True)
        edit = QHBoxLayout()
        for label, w in (("Amp type", self.amp_type), ("Instrument", self.instrument),
                         ("License", self.license), ("Source", self.source)):
            edit.addWidget(QLabel(label))
            edit.addWidget(w, 1 if isinstance(w, QLineEdit) else 0)
        edit.addWidget(save_btn)
        buttons = QHBoxLayout()
        buttons.addWidget(import_btn)
        buttons.addWidget(remove_btn)
        buttons.addStretch(1)
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        self.msg.setTextInteractionFlags(Qt.TextSelectableByMouse)

        lay = QVBoxLayout(self)
        lay.addWidget(hint)
        lay.addWidget(self.table)
        lay.addLayout(edit)
        lay.addLayout(buttons)
        lay.addWidget(self.msg)
        self.reload()

    def reload(self) -> None:
        items = self.lib.all()
        self.table.setRowCount(len(items))
        for row, it in enumerate(items):
            gear = " ".join(x for x in (it.manufacturer, it.model) if x)
            values = (it.name + ("" if it.exists else "  (file missing)"), it.kind.upper(), it.amp_type,
                      it.instrument, gear, it.tone, it.architecture, it.license, it.source)
            for col, v in enumerate(values):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.UserRole, it.id)
                cell.setToolTip(it.path)
                self.table.setItem(row, col, cell)

    def _current_id(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        return self.table.item(rows[0].row(), 0).data(Qt.UserRole) if rows else None

    def _selected(self) -> None:
        item_id = self._current_id()
        if item_id is None:
            return
        it = self.lib.get(item_id)
        self.amp_type.setCurrentText(it.amp_type)
        self.instrument.setCurrentText(it.instrument)
        self.license.setText(it.license)
        self.source.setText(it.source)

    def import_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Import NAM captures or cab IRs", "",
                                                "Captures and IRs (*.nam *.wav *.aif *.aiff *.flac)")
        done, errors = [], []
        for f in files:
            try:
                done.append(self.lib.import_file(Path(f)).name)
            except (CaptureError, OSError) as exc:
                errors.append(str(exc))
        self.reload()
        parts = []
        if done:
            parts.append("Imported: " + ", ".join(done) + ". Select a row to set its amp type and instrument.")
        parts += [f"⚠ {e}" for e in errors]
        self.msg.setText("<br>".join(parts))

    def save_details(self) -> None:
        item_id = self._current_id()
        if item_id is None:
            self.msg.setText("Select a capture first.")
            return
        try:
            it = self.lib.update(item_id, amp_type=self.amp_type.currentText(), instrument=self.instrument.currentText(),
                                 license=self.license.text().strip(), source=self.source.text().strip())
        except CaptureError as exc:
            self.msg.setText(f"⚠ {exc}")
            return
        self.reload()
        self.msg.setText(f"Saved details for {it.name}.")

    def remove(self) -> None:
        item_id = self._current_id()
        if item_id is None:
            return
        it = self.lib.get(item_id)
        if QMessageBox.question(self, "Remove capture",
                                f"Remove '{it.name}' from ToneMatch AI's library? The file stays on disk:\n{it.path}"
                                ) != QMessageBox.Yes:
            return
        self.lib.remove(item_id)
        self.reload()
        self.msg.setText(f"Removed {it.name} from the library (file kept).")
