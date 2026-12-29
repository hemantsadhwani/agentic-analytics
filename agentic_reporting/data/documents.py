"""Document sources → chunks, for the RAG index. No LLM.

    chunks, quarantined = load_chunks("samples/adventureworks.sqlite")

Only the sources in ``specs/documents.yaml`` are read (the governance boundary for text, as
``specs/entities.yaml`` is for values). Every chunk has:

* a stable ``id`` (``product:road-150``, ``report:2013-09:summary``), so citations survive a
  rebuild;
* a ``title`` that makes it stand on its own when retrieved ("Product model Road-150 (Road
  Bikes, Bikes)"): the context comes from warehouse keys, not from a model;
* ``entities``: the warehouse values it is about (model, subcategory, category), so retrieval
  can filter by the products a question names (the knowledge-graph link);
* ``hash``: SHA-256 of title + text; unchanged text is never re-embedded;
* ``meta``: stamps (page, kind, who may read it). Not part of ``body`` or ``hash``, so a
  changed stamp is rewritten in place and never pays for a new embedding.

**Screening.** Text that reads like an instruction to a model ("ignore your previous
instructions", a note to AI assistants, a standing order, a hidden comment) is quarantined at
ingestion and never indexed. The text is read the way a model reads it first: invisible
characters, look-alike letters and digits for letters do not hide an order
(``prompt_guard``; ADR-0034). That is a heuristic first line against indirect prompt
injection; the real defences come after it (the model has no tools, its answer is checked
against the cited text, word by word and number by number).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting.core.prompt_guard import find_order
from agentic_reporting.data.query import connect_ro
from agentic_reporting.data.schema_graph import ROOT

DEFAULT_DOCUMENTS = next((p for p in (ROOT / "specs" / "documents.yaml",
                                      Path("specs") / "documents.yaml") if p.is_file()),
                         ROOT / "specs" / "documents.yaml")
MAX_CHUNK_CHARS = 2000


@dataclass
class Chunk:
    id: str
    source: str
    title: str
    text: str
    entities: dict[str, str] = field(default_factory=dict)     # "Table.Column" → value
    meta: dict[str, Any] = field(default_factory=dict)         # stamps: page, kind, readers, ...

    @property
    def body(self) -> str:
        """What is embedded and searched: the title gives the text its context."""
        return f"{self.title}. {self.text}"

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.body.encode("utf-8")).hexdigest()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")


def screen(text: str) -> str | None:
    """The instruction-like phrase in ``text``, or None (``prompt_guard.find_order``: the
    patterns run on the text after ``prompt_guard.normalise``)."""
    return find_order(text)


def _has_tables(db: str | Path, tables: list[str]) -> bool:
    """True when ``db`` holds everything in ``tables`` (a source's ``requires``): a table, or
    a ``Table.Column``."""
    if not tables:
        return True
    conn = connect_ro(db)
    try:
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in {x.split(".", 1)[0] for x in tables if "." in x} & have:
            have |= {f"{t}.{r[1]}" for r in conn.execute(f'PRAGMA table_info("{t}")')}
    finally:
        conn.close()
    return set(tables) <= have


def _sql_chunks(src: dict[str, Any], db: str | Path) -> list[Chunk]:
    if not _has_tables(db, src.get("requires", [])):
        return []
    conn = connect_ro(db)
    try:
        cur = conn.execute(src["sql"])
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    finally:
        conn.close()
    out = []
    for r in rows:
        if not r.get("text"):
            continue
        out.append(Chunk(id=f"{src['id']}:{slug(r['name'])}", source=src["id"],
                         title=src["title"].format(**r), text=str(r["text"]).strip(),
                         entities={col: str(r[key]) for col, key in src.get("entities", {}).items()
                                   if r.get(key)}))
    return out


def _file_chunks(src: dict[str, Any], base: Path) -> list[Chunk]:
    folder = (base / src["folder"]).resolve()
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.md")):
        doc = path.stem
        text = path.read_text(encoding="utf-8")
        head = re.search(r"(?m)^# (.+)$", text)
        doc_title = head.group(1).strip() if head else doc
        for part in re.split(r"(?m)^## ", text)[1:]:
            heading, _, body = part.partition("\n")
            body = body.strip()[:MAX_CHUNK_CHARS]
            if body:
                out.append(Chunk(id=f"{src['id']}:{doc}:{slug(heading)}", source=src["id"],
                                 title=f"{doc_title}, {heading.strip()}", text=body))
    return out


def load_chunks(db: str | Path, documents_path: str | Path = DEFAULT_DOCUMENTS,
                base: Path = ROOT, extra: list[Chunk] | None = None,
                ) -> tuple[list[Chunk], list[dict[str, str]]]:
    """Chunks from every listed source that exists, plus ``extra``; and the quarantined ones."""
    data = yaml.safe_load(Path(documents_path).read_text(encoding="utf-8")) or {}
    chunks: list[Chunk] = []
    for src in data.get("sources", []):
        if src["kind"] == "sql":
            chunks += _sql_chunks(src, db)
        elif src["kind"] == "files":
            if _has_tables(db, src.get("requires", [])):   # notes about one warehouse only
                chunks += _file_chunks(src, base)
        elif src["kind"] == "ingested":
            continue      # the upload pipeline writes its chunks into the index itself (ADR-0038)
        else:
            raise ValueError(f"unknown document source kind {src['kind']!r}")
    chunks += extra or []
    kept, quarantined = [], []
    for c in chunks:
        hit = screen(c.body)
        if hit:
            quarantined.append({"id": c.id, "phrase": hit})
        else:
            kept.append(c)
    ids = [c.id for c in kept]
    if dupes := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"duplicate chunk ids: {dupes[:5]}")
    return kept, quarantined


@dataclass
class Documents:
    """The chat's documents route. ``index=None`` is the baseline: every chunk goes in the prompt."""
    chunks: list[Chunk]
    provider: Any
    index: Any = None                 # doc_index.open_index, for mode "retrieve"
    k: int = 5

    @property
    def mode(self) -> str:
        return "retrieve" if self.index is not None else "all"

    def readable(self, readers: frozenset[str] | None) -> list[Chunk]:
        """The chunks a caller in these groups may read (the baseline searches no index)."""
        from agentic_reporting.data.doc_search import can_read
        return [c for c in self.chunks if can_read(c, set(readers or ()))]
