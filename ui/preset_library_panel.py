"""Preset Library page: ToneMatch AI's own generated presets (SQLite).

Search / filter, edit metadata, reopen the tone in the Tone Generator, apply,
duplicate, favourite, rate and delete.

Delete removes the record and ToneMatch AI's own generated file only. The
copy OpenStudio imported into its own library is a separate, explicit
action that sends that file to the Recycle Bin after a confirmation.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.app_paths import AppPaths
from core.preset_database import PresetDatabase, PresetRecord, recycle_openstudio_copy

COLUMNS = ("★", "Name", "Song", "Artist", "Mode", "Confidence", "Rating", "Tags", "Applied as", "Modified")


class PresetLibraryPanel(QWidget):
    edit_requested = Signal(object)    # PresetRecord -> reopen in the Tone Generator
    apply_requested = Signal(object)   # PresetRecord -> apply through the Tone Generator

    def __init__(self, paths: AppPaths, library_dirs, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.paths = paths
        self.library_dirs = library_dirs   # callable -> list[Path]
        self.db = PresetDatabase(paths.root)
        self.records: list[PresetRecord] = []

        # -- filters
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search name, song, artist, notes, tags…")
        self.search.textChanged.connect(self.reload)
        self.artist_filter = QLineEdit()
        self.artist_filter.setPlaceholderText("Artist")
        self.artist_filter.textChanged.connect(self.reload)
        self.tag_filter = QComboBox()
        self.tag_filter.currentIndexChanged.connect(self.reload)
        self.fav_only = QCheckBox("Favorites only")
        self.fav_only.toggled.connect(self.reload)
        frow = QHBoxLayout()
        frow.addWidget(self.search, 2)
        frow.addWidget(self.artist_filter, 1)
        frow.addWidget(QLabel("Tag"))
        frow.addWidget(self.tag_filter)
        frow.addWidget(self.fav_only)

        # -- table
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.doubleClicked.connect(lambda _i: self.edit_tone())

        # -- details
        self.name = QLineEdit()
        self.song = QLineEdit()
        self.artist = QLineEdit()
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("comma separated")
        self.rating = QSpinBox()
        self.rating.setRange(0, 5)
        self.rating.setSuffix(" ★")
        self.favorite = QCheckBox("Favorite")
        self.notes = QPlainTextEdit()
        self.notes.setMaximumHeight(70)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Song", self.song)
        form.addRow("Artist", self.artist)
        form.addRow("Tags", self.tags)
        rr = QHBoxLayout()
        rr.addWidget(self.rating)
        rr.addWidget(self.favorite)
        rr.addStretch(1)
        form.addRow("Rating", rr)
        form.addRow("Notes", self.notes)

        save = QPushButton("Save details")
        save.clicked.connect(self.save_details)
        edit = QPushButton("Edit tone…")
        edit.setToolTip("Reopen this tone in the Tone Generator")
        edit.clicked.connect(self.edit_tone)
        apply_btn = QPushButton("Apply to OpenStudio")
        apply_btn.setObjectName("primary")
        apply_btn.clicked.connect(self.apply)
        dup = QPushButton("Duplicate")
        dup.clicked.connect(self.duplicate)
        delete = QPushButton("Delete…")
        delete.clicked.connect(self.delete)
        self.recycle_btn = QPushButton("Remove OpenStudio's copy…")
        self.recycle_btn.setToolTip("Moves the preset OpenStudio imported into its own library to the Recycle Bin")
        self.recycle_btn.clicked.connect(self.recycle_openstudio)
        actions = QHBoxLayout()
        for b in (save, edit, apply_btn, dup, delete, self.recycle_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        self.msg = QLabel()
        self.msg.setWordWrap(True)

        details = QGroupBox("Details")
        dl = QVBoxLayout(details)
        dl.addLayout(form)
        dl.addWidget(self.info)
        dl.addLayout(actions)
        dl.addWidget(self.msg)

        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(details)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        lay = QVBoxLayout(self)
        intro = QLabel("Every preset generated in the Tone Generator is kept here. Deleting one removes only "
                       "ToneMatch AI's own copy; captures, IRs and OpenStudio's library are never touched.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        lay.addLayout(frow)
        lay.addWidget(split, 1)
        self._set_details_enabled(False)
        self.reload()

    # ---------------------------------------------------------------- data
    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.reload()
        super().showEvent(event)

    def _reload_tags(self) -> None:
        current = self.tag_filter.currentData()
        self.tag_filter.blockSignals(True)
        self.tag_filter.clear()
        self.tag_filter.addItem("(any)", None)
        for t in self.db.all_tags():
            self.tag_filter.addItem(t, t)
        idx = self.tag_filter.findData(current)
        self.tag_filter.setCurrentIndex(max(idx, 0))
        self.tag_filter.blockSignals(False)

    def reload(self, *_args, select_id: int | None = None) -> None:
        keep = select_id if select_id is not None else self._current_id()
        self._reload_tags()
        tag = self.tag_filter.currentData()
        self.records = self.db.search(self.search.text(), tags=[tag] if tag else None,
                                      favorites_only=self.fav_only.isChecked(), artist=self.artist_filter.text())
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.records))
        for row, r in enumerate(self.records):
            values = ("★" if r.favorite else "", r.name, r.song, r.artist, r.mode, r.confidence,
                      "★" * r.rating, ", ".join(r.tags), r.openstudio_name, r.modified_utc.replace("T", " "))
            for col, v in enumerate(values):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.UserRole, r.id)
                self.table.setItem(row, col, cell)
        self.table.blockSignals(False)
        if keep is not None:
            for row, r in enumerate(self.records):
                if r.id == keep:
                    self.table.selectRow(row)
                    break
        if self._current_id() is None:
            self._set_details_enabled(False)
            self.info.setText(f"{len(self.records)} preset(s)." if self.records else
                              "No presets yet. Generate one on the Tone Generator page.")

    def _current_id(self) -> int | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.data(Qt.UserRole) if item else None

    def current(self) -> PresetRecord | None:
        pid = self._current_id()
        try:
            return self.db.get(pid) if pid is not None else None
        except KeyError:
            return None

    def _set_details_enabled(self, on: bool) -> None:
        for w in (self.name, self.song, self.artist, self.tags, self.rating, self.favorite, self.notes):
            w.setEnabled(on)

    def _selected(self) -> None:
        r = self.current()
        self._set_details_enabled(r is not None)
        if r is None:
            return
        self.name.setText(r.name)
        self.song.setText(r.song)
        self.artist.setText(r.artist)
        self.tags.setText(", ".join(r.tags))
        self.rating.setValue(r.rating)
        self.favorite.setChecked(r.favorite)
        self.notes.setPlainText(r.notes)
        try:
            tone = r.profile().describe()
        except ValueError:
            tone = "(tone data unreadable)"
        lines = [
            f"<b>Tone:</b> {tone}",
            f"<b>Method:</b> {r.analysis_method or '-'} · <b>confidence:</b> {r.confidence or '-'} · "
            f"<b>equipment profile:</b> {r.equipment_profile or '-'}",
            f"<b>Template:</b> {r.template_path or '-'}",
            f"<b>File:</b> {r.file_path or '(not generated yet)'}",
            f"<b>Created</b> {r.created_utc.replace('T', ' ')} · <b>last applied</b> "
            f"{r.last_applied_utc.replace('T', ' ') or 'never'}"
            + (f" as '{r.openstudio_name}' ({r.apply_status})" if r.openstudio_name else ""),
        ]
        lines += [f"Source: {s}" for s in r.sources]
        self.info.setText("<br>".join(lines))
        self.recycle_btn.setEnabled(bool(r.openstudio_name))

    # ---------------------------------------------------------------- actions
    def save_details(self) -> None:
        r = self.current()
        if r is None:
            return
        name = self.name.text().strip()
        if not name:
            self.msg.setText("⚠ The name cannot be empty.")
            return
        self.db.update(r.id, name=name, song=self.song.text().strip(), artist=self.artist.text().strip(),
                       rating=self.rating.value(), favorite=self.favorite.isChecked(),
                       notes=self.notes.toPlainText().strip(), tags=self.tags.text().split(","))
        self.msg.setText(f"Saved '{name}'.")
        self.reload(select_id=r.id)

    def edit_tone(self) -> None:
        r = self.current()
        if r is not None:
            self.edit_requested.emit(r)

    def apply(self) -> None:
        r = self.current()
        if r is not None:
            self.apply_requested.emit(r)

    def duplicate(self) -> None:
        r = self.current()
        if r is None:
            return
        d = self.db.duplicate(r.id)
        self.msg.setText(f"Duplicated as '{d.name}'. Edit tone… then Generate to give it its own file.")
        self.reload(select_id=d.id)

    def delete(self) -> None:
        r = self.current()
        if r is None:
            return
        if QMessageBox.question(
            self, "Delete preset",
            f"Delete '{r.name}' from ToneMatch AI's preset library?\n\nThis removes the record and ToneMatch AI's "
            "own generated file. It does NOT touch captures, IRs, the template, or OpenStudio's own library"
            + (f" (OpenStudio keeps '{r.openstudio_name}')." if r.openstudio_name else "."),
        ) != QMessageBox.Yes:
            return
        done = self.db.delete(r.id)
        self.msg.setText(" · ".join(done))
        self.reload()

    def recycle_openstudio(self) -> None:
        r = self.current()
        if r is None or not r.openstudio_name:
            return
        if QMessageBox.warning(
            self, "Remove OpenStudio's copy",
            f"Move '{r.openstudio_name}' (and its metadata file) from OpenStudio's NAM Rack preset library to "
            "the Recycle Bin?\n\nIf this preset is loaded in the rack right now, the rack keeps playing it. "
            "You can restore the file from the Recycle Bin.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        try:
            done = recycle_openstudio_copy(r, self.library_dirs())
        except OSError as exc:
            done = [f"⚠ {exc}"]
        self.msg.setText(" · ".join(done))
