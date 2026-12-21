"""ToneMatch AI's own preset library (SQLite, versioned schema).

Every preset the Tone Generator generates is recorded here with how it was
made (mode, analysis method, sources, confidence), the full ToneProfile as
JSON, the template used and the generated import file.

Deleting a record removes only ToneMatch AI's own files: the generated
import bundle in ``<data>\\presets``. It never touches captures, IRs, the
template, backups, or OpenStudio's own preset library. Removing the imported
copy from OpenStudio's library is a separate, explicit call
(:func:`recycle_openstudio_copy`) that sends the file to the Recycle Bin.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

DB_NAME = "presets.db"

# Each entry upgrades the schema by one version. Never edit a released step;
# append a new one.
MIGRATIONS: list[str] = [
    # v1
    """
    CREATE TABLE presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        song TEXT NOT NULL DEFAULT '',
        artist TEXT NOT NULL DEFAULT '',
        instrument TEXT NOT NULL DEFAULT 'bass',
        created_utc TEXT NOT NULL,
        modified_utc TEXT NOT NULL,
        file_path TEXT NOT NULL DEFAULT '',
        template_path TEXT NOT NULL DEFAULT '',
        equipment_profile TEXT NOT NULL DEFAULT '',
        analysis_method TEXT NOT NULL DEFAULT '',
        sources TEXT NOT NULL DEFAULT '[]',
        confidence TEXT NOT NULL DEFAULT '',
        rating INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
        favorite INTEGER NOT NULL DEFAULT 0,
        notes TEXT NOT NULL DEFAULT '',
        profile_json TEXT NOT NULL
    );
    CREATE TABLE preset_tags (
        preset_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
        tag TEXT NOT NULL,
        PRIMARY KEY (preset_id, tag)
    );
    """,
    # v2: remember Applies and the mode
    """
    ALTER TABLE presets ADD COLUMN mode TEXT NOT NULL DEFAULT '';
    ALTER TABLE presets ADD COLUMN openstudio_name TEXT NOT NULL DEFAULT '';
    ALTER TABLE presets ADD COLUMN last_applied_utc TEXT NOT NULL DEFAULT '';
    ALTER TABLE presets ADD COLUMN apply_status TEXT NOT NULL DEFAULT '';
    """,
]
SCHEMA_VERSION = len(MIGRATIONS)
EDITABLE = {"name", "song", "artist", "instrument", "equipment_profile", "rating", "favorite", "notes",
            "profile_json", "file_path", "template_path", "analysis_method", "confidence", "mode"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class PresetRecord:
    id: int
    name: str
    song: str
    artist: str
    instrument: str
    created_utc: str
    modified_utc: str
    file_path: str
    template_path: str
    equipment_profile: str
    analysis_method: str
    sources: list[str]
    confidence: str
    rating: int
    favorite: bool
    notes: str
    profile_json: str
    mode: str = ""
    openstudio_name: str = ""
    last_applied_utc: str = ""
    apply_status: str = ""
    tags: list[str] = field(default_factory=list)

    def profile(self):
        from core.tone_profile import ToneProfile

        return ToneProfile.model_validate_json(self.profile_json)


class PresetDatabase:
    def __init__(self, data_root: Path) -> None:
        self.root = Path(data_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / DB_NAME
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    # ---------------------------------------------------------------- schema
    def version(self) -> int:
        with self._connect() as con:
            return con.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> int:
        con = self._connect()
        try:
            current = con.execute("PRAGMA user_version").fetchone()[0]
            if current > SCHEMA_VERSION:
                raise RuntimeError(f"The preset library was made by a newer ToneMatch AI (schema {current}).")
            for v in range(current, SCHEMA_VERSION):
                con.executescript("BEGIN;" + MIGRATIONS[v] + f"PRAGMA user_version = {v + 1}; COMMIT;")
            return SCHEMA_VERSION
        finally:
            con.close()

    # ---------------------------------------------------------------- CRUD
    def add(self, *, name: str, profile_json: str, file_path: Path | str = "", template_path: Path | str = "",
            song: str = "", artist: str = "", instrument: str = "bass", equipment_profile: str = "",
            analysis_method: str = "", mode: str = "", sources: list[str] | None = None, confidence: str = "",
            tags: list[str] | None = None, notes: str = "") -> PresetRecord:
        now = _now()
        with self._connect() as con:
            cur = con.execute(
                """INSERT INTO presets (name, song, artist, instrument, created_utc, modified_utc, file_path,
                   template_path, equipment_profile, analysis_method, sources, confidence, notes, profile_json, mode)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (name, song, artist, instrument, now, now, str(file_path), str(template_path), equipment_profile,
                 analysis_method, json.dumps(sources or []), confidence, notes, profile_json, mode))
            pid = cur.lastrowid
            self._set_tags(con, pid, tags or [])
        return self.get(pid)

    def get(self, preset_id: int) -> PresetRecord:
        with self._connect() as con:
            row = con.execute("SELECT * FROM presets WHERE id = ?", (preset_id,)).fetchone()
            if row is None:
                raise KeyError(f"No preset with id {preset_id}")
            tags = [r[0] for r in con.execute("SELECT tag FROM preset_tags WHERE preset_id = ? ORDER BY tag",
                                               (preset_id,))]
        return self._record(row, tags)

    @staticmethod
    def _record(row: sqlite3.Row, tags: list[str]) -> PresetRecord:
        d = dict(row)
        d["sources"] = json.loads(d["sources"] or "[]")
        d["favorite"] = bool(d["favorite"])
        return PresetRecord(**d, tags=tags)

    @staticmethod
    def _clean_tags(tags: list[str]) -> list[str]:
        return sorted({t.strip().lower() for t in tags if t and t.strip()})

    def _set_tags(self, con: sqlite3.Connection, pid: int, tags: list[str]) -> None:
        con.execute("DELETE FROM preset_tags WHERE preset_id = ?", (pid,))
        con.executemany("INSERT INTO preset_tags (preset_id, tag) VALUES (?, ?)",
                        [(pid, t) for t in self._clean_tags(tags)])

    def update(self, preset_id: int, *, tags: list[str] | None = None, **fields) -> PresetRecord:
        bad = set(fields) - EDITABLE
        if bad:
            raise ValueError(f"Cannot edit {sorted(bad)}")
        if "rating" in fields and not 0 <= int(fields["rating"]) <= 5:
            raise ValueError("Rating must be 0-5")
        if "favorite" in fields:
            fields["favorite"] = 1 if fields["favorite"] else 0
        for k in ("file_path", "template_path"):
            if k in fields:
                fields[k] = str(fields[k])
        self.get(preset_id)
        with self._connect() as con:
            if fields:
                fields["modified_utc"] = _now()
                con.execute(f"UPDATE presets SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), preset_id))
            if tags is not None:
                self._set_tags(con, preset_id, tags)
                con.execute("UPDATE presets SET modified_utc = ? WHERE id = ?", (_now(), preset_id))
        return self.get(preset_id)

    def mark_applied(self, preset_id: int, openstudio_name: str, status: str) -> PresetRecord:
        with self._connect() as con:
            con.execute("UPDATE presets SET openstudio_name = ?, last_applied_utc = ?, apply_status = ? WHERE id = ?",
                        (openstudio_name, _now(), status, preset_id))
        return self.get(preset_id)

    def duplicate(self, preset_id: int) -> PresetRecord:
        """A new record with the same tone and metadata. The generated file is
        not shared: the copy gets its own file the next time it is generated."""
        r = self.get(preset_id)
        return self.add(name=f"{r.name} (copy)", profile_json=r.profile_json, template_path=r.template_path,
                        song=r.song, artist=r.artist, instrument=r.instrument, equipment_profile=r.equipment_profile,
                        analysis_method=r.analysis_method, mode=r.mode, sources=r.sources, confidence=r.confidence,
                        tags=r.tags, notes=r.notes)

    def search(self, text: str = "", *, tags: list[str] | None = None, favorites_only: bool = False,
               artist: str = "", min_rating: int = 0) -> list[PresetRecord]:
        sql = ["SELECT * FROM presets p WHERE 1=1"]
        args: list = []
        if text.strip():
            like = f"%{text.strip()}%"
            sql.append("AND (p.name LIKE ? OR p.song LIKE ? OR p.artist LIKE ? OR p.notes LIKE ? OR "
                       "EXISTS (SELECT 1 FROM preset_tags t WHERE t.preset_id = p.id AND t.tag LIKE ?))")
            args += [like] * 5
        if artist.strip():
            sql.append("AND p.artist LIKE ?")
            args.append(f"%{artist.strip()}%")
        if favorites_only:
            sql.append("AND p.favorite = 1")
        if min_rating:
            sql.append("AND p.rating >= ?")
            args.append(int(min_rating))
        for tag in self._clean_tags(tags or []):
            sql.append("AND EXISTS (SELECT 1 FROM preset_tags t WHERE t.preset_id = p.id AND t.tag = ?)")
            args.append(tag)
        sql.append("ORDER BY p.favorite DESC, p.modified_utc DESC, p.id DESC")
        with self._connect() as con:
            rows = con.execute(" ".join(sql), args).fetchall()
            out = []
            for row in rows:
                tags_ = [r[0] for r in con.execute("SELECT tag FROM preset_tags WHERE preset_id = ? ORDER BY tag",
                                                    (row["id"],))]
                out.append(self._record(row, tags_))
        return out

    def all_tags(self) -> list[str]:
        with self._connect() as con:
            return [r[0] for r in con.execute("SELECT DISTINCT tag FROM preset_tags ORDER BY tag")]

    def delete(self, preset_id: int, *, delete_file: bool = True) -> list[str]:
        """Delete the record and (optionally) ToneMatch AI's own generated file.

        Returns what was done, for the log. A file is only removed when it is
        inside ``<data>\\presets``; anything else (captures, IRs, templates,
        backups, OpenStudio's library) is never touched.
        """
        r = self.get(preset_id)
        done = []
        if delete_file and r.file_path:
            p = Path(r.file_path)
            if is_own_preset_file(p, self.root):
                if p.is_file():
                    p.unlink()
                    done.append(f"Deleted ToneMatch AI's generated file {p.name}")
            else:
                done.append(f"Kept {p} (not one of ToneMatch AI's own generated files)")
        with self._connect() as con:
            con.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
        done.append(f"Removed '{r.name}' from the ToneMatch preset library")
        return done


def is_own_preset_file(path: Path, data_root: Path) -> bool:
    """True only for a generated .ospreset directly inside ``<data>\\presets``."""
    try:
        p = Path(path).resolve()
        own = (Path(data_root) / "presets").resolve()
    except OSError:
        return False
    return p.parent == own and p.suffix.lower() == ".ospreset"


def recycle(path: Path) -> None:
    """Send a file to the Windows Recycle Bin (undoable)."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, str(Path(path).resolve()) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise OSError(f"Could not move {path} to the Recycle Bin (code {rc}).")


def recycle_openstudio_copy(record: PresetRecord, library_dirs: list[Path]) -> list[str]:
    """Move the copy OpenStudio imported for ``record`` to the Recycle Bin.

    Only the exact file ``<library>\\<openstudio_name>.ospreset`` (and its
    ``.metadata.json``) is touched. The caller must confirm with the user first.
    """
    if not record.openstudio_name:
        return ["This preset was never applied, so OpenStudio has no copy of it."]
    done = []
    for d in library_dirs:
        for suffix in (".ospreset", ".ospreset.metadata.json"):
            p = Path(d) / f"{record.openstudio_name}{suffix}"
            if p.is_file():
                recycle(p)
                done.append(f"Moved {p.name} from OpenStudio's library to the Recycle Bin")
    return done or [f"No '{record.openstudio_name}' found in OpenStudio's library (already removed?)."]
