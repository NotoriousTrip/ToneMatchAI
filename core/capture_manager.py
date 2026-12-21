"""A local library of NAM captures (.nam) and cabinet impulse responses (IRs).

* Stored in SQLite at ``<data>\\captures.db``.
* Importing copies the file into ``<data>\\captures`` (or
  ``<data>\\impulse_responses``) so the library stays self-contained and can
  move with the data folder; the original file is never changed.
* ``.nam`` files are JSON. We read ``architecture``, ``sample_rate`` and the
  trainer's standard ``metadata`` fields (``name``, ``gear_make``,
  ``gear_model``, ``gear_type``, ``tone_type``, ``modeled_by``, loudness...).
  Many captures have none of these; the user can fill them in.
* IRs are read with soundfile (length, sample rate, channels).

ToneMatch AI does not create captures from songs. When nothing in the library
fits, :func:`best_match` says which kind of capture to obtain and the caller
falls back to an EQ approximation.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

AMP_TYPES = ("vintage_tube", "vintage_solid_state", "modern_solid_state", "modern_tube", "di_preamp", "unknown")
AMP_TYPE_LABELS = {
    "vintage_tube": "vintage tube bass amp (e.g. an Ampeg B-15/SVT-style capture)",
    "vintage_solid_state": "vintage solid-state bass amp",
    "modern_solid_state": "modern solid-state bass amp (e.g. a Gallien-Krueger-style capture)",
    "modern_tube": "modern tube bass amp",
    "di_preamp": "bass DI/preamp",
    "unknown": "bass amp",
}
TONE_TYPES = ("clean", "crunch", "overdrive", "hi_gain", "fuzz")
MAX_NAM_BYTES = 50 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('nam', 'ir')),
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    amp_type TEXT NOT NULL DEFAULT 'unknown',
    manufacturer TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    gear_type TEXT NOT NULL DEFAULT '',
    tone TEXT NOT NULL DEFAULT '',
    instrument TEXT NOT NULL DEFAULT 'unknown',
    architecture TEXT NOT NULL DEFAULT '',
    sample_rate REAL,
    license TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    added_utc TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
EDITABLE = ("name", "amp_type", "manufacturer", "model", "gear_type", "tone", "instrument", "license", "source", "notes")


class CaptureError(Exception):
    pass


@dataclass
class CaptureItem:
    id: int
    kind: str
    name: str
    path: str
    amp_type: str = "unknown"
    manufacturer: str = ""
    model: str = ""
    gear_type: str = ""
    tone: str = ""
    instrument: str = "unknown"
    architecture: str = ""
    sample_rate: float | None = None
    license: str = ""
    source: str = ""
    notes: str = ""
    added_utc: str = ""

    @property
    def exists(self) -> bool:
        return Path(self.path).is_file()

    def label(self) -> str:
        gear = " ".join(x for x in (self.manufacturer, self.model) if x)
        return f"{self.name}" + (f" ({gear})" if gear else "")


@dataclass
class CaptureMatch:
    item: CaptureItem | None
    score: float
    reasons: list[str] = field(default_factory=list)
    recommendation: str | None = None   # set when nothing in the library fits well

    @property
    def good(self) -> bool:
        return self.item is not None and self.recommendation is None


def read_nam_metadata(path: Path) -> dict:
    """Read the descriptive fields of a .nam file (weights are skipped)."""
    if path.stat().st_size > MAX_NAM_BYTES:
        raise CaptureError(f"{path.name} is larger than 50 MB; it does not look like a .nam capture.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CaptureError(f"{path.name} is not a valid .nam file (not JSON): {exc}") from exc
    if not isinstance(data, dict) or "architecture" not in data or "weights" not in data and "config" not in data:
        raise CaptureError(f"{path.name} is not a NAM capture (no architecture/weights).")
    meta = data.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}

    def s(key: str) -> str:
        v = meta.get(key)
        return v.strip() if isinstance(v, str) else ""

    return {
        "architecture": str(data.get("architecture", "")),
        "version": str(data.get("version", "")),
        "sample_rate": float(data["sample_rate"]) if isinstance(data.get("sample_rate"), (int, float)) else None,
        "name": s("name"),
        "manufacturer": s("gear_make"),
        "model": s("gear_model"),
        "gear_type": s("gear_type"),
        "tone": s("tone_type"),
        "modeled_by": s("modeled_by"),
        "loudness": meta.get("loudness") if isinstance(meta.get("loudness"), (int, float)) else None,
    }


def read_ir_info(path: Path) -> dict:
    import soundfile as sf

    try:
        info = sf.info(str(path))
    except Exception as exc:  # soundfile raises RuntimeError/LibsndfileError
        raise CaptureError(f"{path.name} could not be read as an impulse response: {exc}") from exc
    if info.frames <= 0:
        raise CaptureError(f"{path.name} is empty.")
    seconds = info.frames / info.samplerate
    if seconds > 2.0:
        raise CaptureError(f"{path.name} is {seconds:.1f} s long; cabinet IRs are normally under 1 s.")
    return {"sample_rate": float(info.samplerate), "channels": info.channels, "seconds": seconds}


def guess_amp_type(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("b-15", "b15", "svt", "portaflex", "tube", "valve", "bassman", "hiwatt", "orange ad200")):
        return "vintage_tube"
    if any(k in t for k in ("gk", "gallien", "800rb", "2001rb", "markbass", "darkglass", "ampeg pf")):
        return "modern_solid_state"
    if "acoustic 360" in t or "acoustic 370" in t:
        return "vintage_solid_state"
    if any(k in t for k in ("di ", " di", "preamp", "sansamp", "bdi")):
        return "di_preamp"
    return "unknown"


class CaptureLibrary:
    def __init__(self, data_root: Path) -> None:
        self.root = Path(data_root)
        self.db_path = self.root / "captures.db"
        self.root.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    # ------------------------------------------------------------- queries
    def all(self, kind: str | None = None) -> list[CaptureItem]:
        sql, args = "SELECT * FROM items", ()
        if kind:
            sql, args = sql + " WHERE kind = ?", (kind,)
        with self._connect() as con:
            return [CaptureItem(**dict(r)) for r in con.execute(sql + " ORDER BY name", args)]

    def get(self, item_id: int) -> CaptureItem:
        with self._connect() as con:
            row = con.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise CaptureError(f"No capture with id {item_id}")
        return CaptureItem(**dict(row))

    # ------------------------------------------------------------- changes
    def import_file(self, src: Path, *, copy: bool = True, **fields) -> CaptureItem:
        src = Path(src)
        if not src.is_file():
            raise CaptureError(f"File not found: {src}")
        suffix = src.suffix.lower()
        if suffix == ".nam":
            kind, meta = "nam", read_nam_metadata(src)
            dest_dir = self.root / "captures"
        elif suffix in (".wav", ".aif", ".aiff", ".flac"):
            kind, meta = "ir", read_ir_info(src)
            dest_dir = self.root / "impulse_responses"
        else:
            raise CaptureError(f"{src.name}: only .nam captures and .wav/.aiff/.flac IRs can be imported.")

        dest = src
        if copy and dest_dir.resolve() not in src.resolve().parents:
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / src.name
            n = 2
            while dest.exists():
                dest = dest_dir / f"{src.stem} ({n}){src.suffix}"
                n += 1
            shutil.copy2(src, dest)
        dest = dest.resolve()

        values = {
            "kind": kind,
            "name": meta.get("name") or src.stem,
            "path": str(dest),
            "architecture": meta.get("architecture", "") if kind == "nam" else "IR",
            "sample_rate": meta.get("sample_rate"),
            "manufacturer": meta.get("manufacturer", ""),
            "model": meta.get("model", ""),
            "gear_type": meta.get("gear_type", "") if kind == "nam" else "cab",
            "tone": meta.get("tone", ""),
            "notes": f"Modeled by {meta['modeled_by']}" if meta.get("modeled_by") else "",
        }
        values["amp_type"] = guess_amp_type(f"{values['name']} {values['manufacturer']} {values['model']}") if kind == "nam" else "unknown"
        for key, val in fields.items():
            if key not in EDITABLE:
                raise CaptureError(f"Unknown field {key}")
            if val is not None:
                values[key] = val
        self._check(values)
        with self._connect() as con:
            existing = con.execute("SELECT id FROM items WHERE path = ?", (values["path"],)).fetchone()
            if existing:
                return self.get(existing["id"])
            cols = ", ".join(values)
            cur = con.execute(f"INSERT INTO items ({cols}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
            new_id = cur.lastrowid
        return self.get(new_id)

    def update(self, item_id: int, **fields) -> CaptureItem:
        bad = set(fields) - set(EDITABLE)
        if bad:
            raise CaptureError(f"Cannot edit {sorted(bad)}")
        current = self.get(item_id).__dict__ | fields
        self._check(current)
        if fields:
            with self._connect() as con:
                con.execute(f"UPDATE items SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), item_id))
        return self.get(item_id)

    def remove(self, item_id: int) -> None:
        """Forget an item. The file itself is left where it is."""
        with self._connect() as con:
            con.execute("DELETE FROM items WHERE id = ?", (item_id,))

    @staticmethod
    def _check(values: dict) -> None:
        if values.get("amp_type", "unknown") not in AMP_TYPES:
            raise CaptureError(f"amp_type must be one of {AMP_TYPES}")
        if values.get("instrument", "unknown") not in ("bass", "guitar", "unknown"):
            raise CaptureError("instrument must be bass, guitar or unknown")

    # ------------------------------------------------------------- matching
    def best_match(self, amp_type: str | None, *, want_drive: bool = False, kind: str = "nam") -> CaptureMatch:
        return best_match(self.all(kind), amp_type, want_drive=want_drive)


def score_capture(item: CaptureItem, amp_type: str | None, *, want_drive: bool = False) -> tuple[float, list[str]]:
    score, reasons = 0.0, []
    if not item.exists:
        return -100.0, ["file is missing"]
    if amp_type and item.amp_type == amp_type:
        score += 5
        reasons.append(f"amp type matches ({amp_type})")
    elif amp_type and item.amp_type != "unknown":
        related = {"vintage_tube": "modern_tube", "modern_tube": "vintage_tube",
                   "vintage_solid_state": "modern_solid_state", "modern_solid_state": "vintage_solid_state"}
        if related.get(amp_type) == item.amp_type:
            score += 2
            reasons.append(f"related amp type ({item.amp_type})")
        else:
            score -= 1
            reasons.append(f"different amp type ({item.amp_type})")
    if item.instrument == "bass":
        score += 3
        reasons.append("made for bass")
    elif item.instrument == "guitar":
        score -= 3
        reasons.append("guitar capture")
    if item.gear_type in ("amp", "amp_cab", "preamp", "amp_pedal_cab", "pedal_amp"):
        score += 1
        reasons.append(f"gear type {item.gear_type}")
    dirty = item.tone in ("crunch", "overdrive", "hi_gain", "fuzz")
    if item.tone:
        if dirty == want_drive:
            score += 1
            reasons.append(f"tone '{item.tone}' fits")
        else:
            score -= 1
            reasons.append(f"tone '{item.tone}' does not fit")
    return score, reasons


GOOD_ENOUGH = 5.0


def best_match(items: list[CaptureItem], amp_type: str | None, *, want_drive: bool = False) -> CaptureMatch:
    wanted = AMP_TYPE_LABELS.get(amp_type or "unknown", AMP_TYPE_LABELS["unknown"])
    advice = (f"Recommend obtaining a {'driven ' if want_drive else 'clean '}{wanted} NAM capture "
              f"and importing it in My Equipment. Until then the tone is approximated with EQ only.")
    if not items:
        return CaptureMatch(None, 0.0, ["the capture library is empty"], advice)
    scored = sorted(((score_capture(i, amp_type, want_drive=want_drive), i) for i in items),
                    key=lambda x: (-x[0][0], x[1].name))
    (score, reasons), item = scored[0]
    if score <= 0:  # nothing known about it, or a poor fit: do not pretend it is "closest"
        return CaptureMatch(None, score, ["no capture in the library fits (or none has amp details set)"], advice)
    if not amp_type or amp_type == "unknown" or (item.amp_type == amp_type and score >= GOOD_ENOUGH):
        return CaptureMatch(item, score, reasons)
    return CaptureMatch(item, score, reasons + ["closest available, not a real match"], advice)
