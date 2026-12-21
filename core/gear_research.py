"""What gear did the artist use? Local, sourced answers - or an honest estimate.

What it is
----------
* ``config/gear_db.json`` - a small curated database (pydantic-validated).
  Every fact has ``status`` (verified / reported / estimate), ``sources`` and
  ``notes``. Nothing in it was invented; facts that could not be found on the
  cited page were left out.
* :class:`ResearchProvider` - a pluggable lookup interface.
  :class:`LocalDBProvider` is the default. :class:`WebResearchProvider` is a
  stub for a future web/LLM lookup; it is disabled unless the user configures
  it in ``<data>\\config\\research.json`` and it never runs silently.
* :func:`research_gear` asks the providers in order. When none knows the
  artist it returns a genre/style approximation labelled
  "Estimate: no verified gear information".

Title+Artist mode never analyses audio and never claims to.

How it turns gear into tone
---------------------------
Fact tags (``p_bass``, ``flatwound``, ``pick``, ``fuzz``, ``amp:vintage_tube``
...) map to small baseline EQ tilts and compressor/drive hints. Those
mappings are ToneMatch AI's own rules of thumb, so the resulting tone is
always an *estimate*, even when the gear facts themselves are verified.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.tone_profile import GRAPHIC_EQ_BANDS_HZ

DEFAULT_DB = Path(__file__).resolve().parents[1] / "config" / "gear_db.json"
Status = Literal["verified", "reported", "estimate"]
CATEGORIES = ("bass", "pickups", "strings", "amp", "cab", "pedals", "technique", "recording")


class GearFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["bass", "pickups", "strings", "amp", "cab", "pedals", "technique", "recording"]
    value: str = Field(min_length=1)
    status: Status
    tags: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    notes: str = ""

    @field_validator("sources")
    @classmethod
    def _urls(cls, v: list[str]) -> list[str]:
        for url in v:
            if not re.match(r"^https://\S+$", url):
                raise ValueError(f"Source must be an https URL: {url!r}")
        return v

    def model_post_init(self, __context) -> None:  # noqa: D401
        if self.status in ("verified", "reported") and not self.sources:
            raise ValueError(f"'{self.value}' is marked {self.status} but has no source")


class ArtistEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    genres: list[str] = Field(default_factory=list)
    songs: list[str] = Field(default_factory=list)
    facts: list[GearFact] = Field(min_length=1)


class GearDB(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: Literal[1]
    artists: list[ArtistEntry]

    @classmethod
    def load(cls, path: Path = DEFAULT_DB) -> "GearDB":
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# ----------------------------------------------------------------- results
@dataclass
class ToneHints:
    """ToneMatch AI rules of thumb (always estimates)."""

    eq_tilt_db: dict[int, float] = field(default_factory=lambda: {hz: 0.0 for hz in GRAPHIC_EQ_BANDS_HZ})
    amp_type: str | None = None              # e.g. vintage_tube, modern_solid_state
    compression: float = 0.0                 # 0..1 suggested amount
    drive: float = 0.0                       # 0..1 suggested amount
    reasons: list[str] = field(default_factory=list)


@dataclass
class GearReport:
    artist: str
    title: str
    method: str                     # "local_db" | "style_estimate" | provider name
    matched_artist: str | None
    facts: list[GearFact]
    hints: ToneHints
    confidence: str
    notes: list[str] = field(default_factory=list)

    @property
    def sources(self) -> list[str]:
        seen: list[str] = []
        for f in self.facts:
            for s in f.sources:
                if s not in seen:
                    seen.append(s)
        return seen

    def lines(self) -> list[str]:
        head = (f"Gear for {self.matched_artist}" if self.matched_artist else
                "Estimate: no verified gear information")
        out = [f"{head} (method: {self.method}; no audio analysed in this step). Confidence: {self.confidence}."]
        for f in self.facts:
            out.append(f"  [{f.status}] {f.category}: {f.value}" + (f" ({f.notes})" if f.notes else ""))
        out += [f"  Tone rule (estimate): {r}" for r in self.hints.reasons]
        out += [f"  Note: {n}" for n in self.notes]
        out += [f"  Source: {s}" for s in self.sources]
        return out


# ----------------------------------------------------------------- providers
class ResearchProvider(Protocol):
    name: str

    def lookup(self, artist: str, title: str) -> tuple[ArtistEntry, list[GearFact]] | None: ...


class LocalDBProvider:
    name = "local_db"

    def __init__(self, db: GearDB | None = None, path: Path = DEFAULT_DB) -> None:
        self.db = db or GearDB.load(path)

    def lookup(self, artist: str, title: str) -> tuple[ArtistEntry, list[GearFact]] | None:
        wanted = _norm(artist)
        if not wanted:
            return None
        for entry in self.db.artists:
            names = [_norm(entry.name)] + [_norm(a) for a in entry.aliases]
            if wanted in names:
                return entry, list(entry.facts)
        return None


class ProviderNotConfigured(RuntimeError):
    pass


class WebResearchProvider:
    """Placeholder for an online lookup (web search or an LLM the user configures).

    Disabled by default. ToneMatch AI ships without any paid API; enabling this
    requires ``{"web_research": {"enabled": true, ...}}`` in
    ``<data>\\config\\research.json`` and an implementation. Results from such
    a provider must be returned as ``status="reported"`` with sources.
    """

    name = "web"

    def __init__(self, config_dir: Path) -> None:
        cfg = config_dir / "research.json"
        try:
            self.config = json.loads(cfg.read_text(encoding="utf-8")).get("web_research", {})
        except (OSError, ValueError):
            self.config = {}

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled"))

    def lookup(self, artist: str, title: str):
        if not self.enabled:
            return None
        raise ProviderNotConfigured("Web research is enabled in research.json but no backend is implemented yet.")


# ----------------------------------------------------------------- rules of thumb
TAG_RULES: dict[str, tuple[dict[int, float], float, float, str]] = {
    # tag: (eq tilt, compression, drive, reason)
    "flatwound": ({2000: -1.0, 4000: -2.0, 8000: -3.0}, 0.0, 0.0, "flatwound strings: fewer highs"),
    "pick": ({1000: 0.5, 2000: 1.0, 4000: 1.0}, 0.1, 0.0, "pick attack: more upper-mid definition"),
    "fingers": ({4000: -0.5}, 0.0, 0.0, "finger plucking: softer attack"),
    "p_bass": ({250: 0.5, 500: 0.5}, 0.0, 0.0, "P-bass: thick low mids"),
    "j_bass": ({125: 0.5, 1000: 0.5, 2000: 0.5}, 0.0, 0.0, "J-bass: scooped, more growl"),
    "ric": ({125: -0.5, 1000: 1.0, 2000: 1.5}, 0.0, 0.1, "Rickenbacker: bright, trebly clank"),
    "hofner": ({65: -1.0, 250: 1.0, 4000: -1.5}, 0.0, 0.0, "Höfner: short-scale thump"),
    "fretless": ({500: 0.5, 1000: 1.0}, 0.15, 0.0, "fretless: vocal mids"),
    "fuzz": ({}, 0.0, 0.6, "fuzz pedal: strong drive"),
    "modern_active": ({65: 0.5, 4000: 0.5}, 0.1, 0.0, "modern active bass: extended lows/highs"),
}
AMP_RULES: dict[str, tuple[dict[int, float], float, float, str]] = {
    "vintage_tube": ({4000: -1.0, 8000: -2.0}, 0.2, 0.1, "vintage tube amp: warm, soft top end"),
    "vintage_solid_state": ({250: 0.5}, 0.1, 0.0, "vintage solid-state amp: clean and punchy"),
    "modern_solid_state": ({65: 0.5, 2000: 0.5}, 0.1, 0.0, "modern solid-state amp: tight lows, clear mids"),
}
GENRE_RULES: dict[str, tuple[dict[int, float], float, float, str | None, str]] = {
    # genre keyword: (eq tilt, compression, drive, amp type, reason)
    "motown": ({250: 1.0, 4000: -1.5, 8000: -2.0}, 0.2, 0.0, "vintage_tube", "Motown/soul: round, dark"),
    "soul": ({250: 1.0, 4000: -1.0}, 0.2, 0.0, "vintage_tube", "soul: round, warm"),
    "funk": ({65: 0.5, 500: -1.0, 2000: 1.0}, 0.35, 0.0, "modern_solid_state", "funk: scooped, punchy, compressed"),
    "jazz": ({250: 0.5, 4000: -1.0}, 0.1, 0.0, "vintage_solid_state", "jazz: warm, natural"),
    "metal": ({500: -1.0, 1000: 0.5, 2000: 1.5}, 0.35, 0.4, "modern_solid_state", "metal: tight, aggressive, driven"),
    "punk": ({500: 0.5, 1000: 1.0}, 0.3, 0.3, "vintage_tube", "punk: midrange bite, some grit"),
    "rock": ({500: 0.5, 1000: 0.5}, 0.25, 0.15, "vintage_tube", "rock: solid mids, light grit"),
    "pop": ({65: 0.5, 2000: 0.5}, 0.3, 0.0, "modern_solid_state", "pop: even, controlled"),
    "reggae": ({65: 1.5, 2000: -1.5, 4000: -2.0}, 0.2, 0.0, "vintage_tube", "reggae: deep lows, little treble"),
}


def _add(t: dict[int, float], tilt: dict[int, float]) -> None:
    for hz, db in tilt.items():
        t[hz] = round(max(-3.0, min(3.0, t[hz] + db)), 2)  # baseline tilts stay small


def hints_from(facts: list[GearFact], genres: list[str]) -> ToneHints:
    h = ToneHints()
    for f in facts:
        for tag in f.tags:
            if tag.startswith("amp:"):
                h.amp_type = h.amp_type or tag[4:]
                rule = AMP_RULES.get(tag[4:])
            else:
                rule = TAG_RULES.get(tag)
            if rule:
                tilt, comp, drive, reason = rule
                _add(h.eq_tilt_db, tilt)
                h.compression = max(h.compression, comp)
                h.drive = max(h.drive, drive)
                if reason not in h.reasons:
                    h.reasons.append(reason)
    rule = next((GENRE_RULES[k] for g in genres for k in GENRE_RULES if k in _norm(g)), None)
    if rule:  # only the first recognised genre counts
        tilt, comp, drive, amp, reason = rule
        if not facts:  # genre only shapes the EQ when there are no gear facts
            _add(h.eq_tilt_db, tilt)
        h.compression = max(h.compression, comp)
        h.drive = max(h.drive, drive)
        h.amp_type = h.amp_type or amp
        h.reasons.append(reason)
    return h


def research_gear(
    artist: str,
    title: str = "",
    genre: str = "",
    providers: list[ResearchProvider] | None = None,
) -> GearReport:
    providers = providers if providers is not None else [LocalDBProvider()]
    notes: list[str] = []
    for p in providers:
        try:
            hit = p.lookup(artist, title)
        except ProviderNotConfigured as exc:
            notes.append(f"{p.name}: {exc}")
            continue
        if hit:
            entry, facts = hit
            genres = [genre] if genre else entry.genres
            h = hints_from(facts, genres)
            verified = sum(f.status == "verified" for f in facts)
            conf = ("medium (sourced gear; tone rules are estimates)" if verified else
                    "low (gear only reported; tone rules are estimates)")
            if title and entry.songs and _norm(title) not in [_norm(s) for s in entry.songs]:
                notes.append("Gear is listed per artist, not for this specific song.")
            elif title:
                notes.append("Gear is listed per artist; the gear on this exact recording may differ.")
            return GearReport(artist, title, p.name, entry.name, facts, h, conf, notes)

    h = hints_from([], [genre] if genre else [])
    if not h.reasons:
        h.reasons.append("no genre given: neutral starting point")
    notes.append("Estimate: no verified gear information for this artist. The tone below is a genre/style guess.")
    return GearReport(artist, title, "style_estimate", None, [], h, "low (style estimate)", notes)
