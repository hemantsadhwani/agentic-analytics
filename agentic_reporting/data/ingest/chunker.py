"""Parsed document -> stamped chunks, for the RAG index (ADR-0038). No LLM, no network.

    chunks = chunk(doc, captions, title="Price list", stamps=Stamps(mentions=value_index.mentions))

The answer checker trusts every number that appears in a cited chunk, so a chunk must carry
its own context. That drives every rule here:

* **Page furniture goes first.** A header or footer repeated on most pages ("Price list 2014,
  page 3") would otherwise turn up in every search. ``furniture`` finds it by text with the
  digits removed, so changing page numbers do not hide it.
* **Text is cut only at paragraph or sentence ends.** Half a sentence can change its meaning
  ("not available in" / "Black"). One section never shares a chunk with another.
* **A table row never leaves its column names.** Each row is written as one sentence that names
  every column ("List price: 2,294.99"), so a retrieved row cannot be read against the wrong
  header. Group rows (a sub-heading inside the table) start a new chunk and label it; a table
  continued over a page break keeps its title, header and group.
* **Pictures come in only through a caption.** A vision model's caption is a claim, so it is
  stamped ``read_by`` model and stays unconfirmed until a second read agrees (``ingest.checks``).
* **Every chunk is stamped** (``meta``): document, pages, box, section, who may read it, which
  parser ran, who read the text (the weakest reader wins: model > ocr > code) and whether its
  numbers were confirmed. The index filters on those stamps; nothing is inferred later.
* **Confirmed is counted piece by piece.** A chunk is made of pieces (its headings, its
  paragraphs, its rows, a caption). A piece is a claim only when pixels gave it AND it holds a
  digit; every such piece must be confirmed. So a caption with no number under the heading
  "Mountain-200" is fine when code read that heading, and is not when a model read it.
* **Ids are stable.** ``doc:<doc_id>:p<page>:<kind><element index>[:<part>]`` depends only on
  where the chunk starts, so a change on a later page never renames an earlier chunk, and a
  citation survives a rebuild.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.model import EVERYONE, SOURCE, Caption, Element, ParsedDoc, ReadBy

MAX_TEXT_CHARS = 1200      # a text chunk's longest text: small enough to embed and cite as one idea
TABLE_ROWS = 10            # rows per chunk when the table has no group rows
MAX_TABLE_ROWS = 15        # hard cap per chunk, even inside one group
SKIP_FIGURES = {"placeholder", "logo"}   # say nothing a question could be about

_WEAKNESS: dict[str, int] = {"code": 0, "ocr": 1, "model": 2}
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")

Ref = tuple[int, int]      # (page number, element index on that page)


def _norm_furniture(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d", "", text)).strip().lower()


def furniture(doc: ParsedDoc) -> set[str]:
    """Normalised texts (digits removed, whitespace collapsed, lower case) of headings and text
    elements that appear on more than half of the pages, and on at least two: headers and
    footers. One page is never furniture: a one-page document has no repetition to learn from."""
    pages_with: dict[str, set[int]] = {}
    for page in doc.pages:
        for e in page.elements:
            if e.kind in ("heading", "text"):
                pages_with.setdefault(_norm_furniture(e.text), set()).add(page.number)
    n = len(doc.pages)
    return {t for t, ps in pages_with.items() if len(ps) >= 2 and len(ps) > n / 2}


@dataclass
class _Draft:
    """A chunk before its id is final (the part counter needs every chunk of one element)."""
    base: str
    kind: str
    section: str
    title: str
    text: str
    refs: list[Ref]
    reads: list[tuple[Ref, str]]        # (element, who read it), one per contributing piece
    box: Any
    claims: list[Ref] = field(default_factory=list)   # pieces read from pixels that hold a digit
    extra: dict[str, Any] = field(default_factory=dict)
    read_by: str | None = None          # set for figures, which are model claims by definition


@dataclass
class _Table:
    """The table being written; survives a page break when the next part says ``continued``."""
    title: str
    header: list[str]
    section: str
    group: str | None = None
    lines: list[str] = field(default_factory=list)
    refs: list[Ref] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    claims: list[Ref] = field(default_factory=list)
    heads: list[tuple[Ref, str, str]] = field(default_factory=list)   # the headings above it
    ok: bool | None = None                    # were the open chunk's rows confirmed (or read by code)?
    first: tuple[Ref, Any] | None = None      # (ref, box) of the element the open chunk starts in


def _sentences(text: str) -> list[str]:
    """Pieces of one over-long paragraph, each at most MAX_TEXT_CHARS, cut only at sentence
    ends. A single sentence longer than the limit stays whole: cutting it would change it."""
    pieces: list[str] = []
    cur = ""
    for s in _SENTENCE_END.split(text):
        if cur and len(cur) + 1 + len(s) > MAX_TEXT_CHARS:
            pieces.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}" if cur else s
    if cur:
        pieces.append(cur)
    return pieces


def _row_sentence(header: list[str], row: list[str]) -> str:
    parts = []
    for i, cell in enumerate(row):
        cell = str(cell).strip()
        if not cell:
            continue
        name = header[i].strip() if i < len(header) and header[i].strip() else f"Column {i + 1}"
        parts.append(f"{name}: {cell}")
    return "; ".join(parts) + "."


def _is_group(row: list[str]) -> bool:
    return sum(1 for c in row if str(c).strip()) == 1


def _weakest(reads: Iterable[str]) -> str:
    return max(reads, key=lambda r: _WEAKNESS[r], default="code")


def _claims(pieces: list[tuple[Ref, str, str]]) -> list[Ref]:
    """The pieces that are claims: read from pixels (not ``code``) and holding a digit."""
    return list(dict.fromkeys(ref for ref, read_by, text in pieces
                              if read_by != "code" and re.search(r"\d", text)))


def _title(doc_title: str, page: int, section: str, tail: str = "") -> str:
    return ", ".join(p for p in (doc_title.strip(), f"page {page}", section, tail) if p)


@dataclass(frozen=True)
class Stamps:
    """What every chunk of one document is stamped with besides its own place: who may read it,
    the warehouse values its text names, and which parts a second source confirmed."""
    readers: Sequence[str] = (EVERYONE,)
    # ``mentions(text)`` names the warehouse values in a text: ``{"Table.Column": [values]}``
    mentions: Callable[[str], dict[str, list[str]]] | None = None
    confirmed: Collection[Ref] = frozenset()      # (page, element index) a second read confirmed


@dataclass
class _Unit:
    """One paragraph (or one piece of an over-long one) waiting to be joined into a text chunk."""
    text: str
    ref: Ref
    read_by: ReadBy
    box: Any


def _split_long(units: list[_Unit]) -> list[_Unit]:
    """The units, an over-long paragraph cut into pieces at sentence ends."""
    out: list[_Unit] = []
    for unit in units:
        if len(unit.text) <= MAX_TEXT_CHARS:
            out.append(unit)
        else:
            out += [_Unit(piece, unit.ref, unit.read_by, unit.box) for piece in _sentences(unit.text)]
    return out


def _groups_of(units: list[_Unit]) -> list[list[_Unit]]:
    """The units joined into runs whose text stays within MAX_TEXT_CHARS."""
    groups: list[list[_Unit]] = []
    current: list[_Unit] = []
    for unit in units:
        if current and len("\n\n".join(u.text for u in current)) + 2 + len(unit.text) > MAX_TEXT_CHARS:
            groups.append(current)
            current = []
        current.append(unit)
    if current:
        groups.append(current)
    return groups


def _table_draft(table: _Table, doc_title: str) -> _Draft:
    """The open chunk of ``table`` as a draft: its title and group, then one sentence per row."""
    assert table.first is not None
    (page, idx), box = table.first
    head = " ".join(p for p in (f"Table: {table.title}." if table.title else "",
                                f"Group: {table.group}." if table.group else "") if p)
    text = "\n".join(([head] if head else []) + table.lines)
    return _Draft(base=f"p{page}:tb{idx}", kind="table", section=table.section,
                  title=_title(doc_title, page, table.section,
                               f"table {table.title}" if table.title else "table"),
                  text=text, refs=list(dict.fromkeys(table.refs)),
                  reads=list(zip(table.refs, table.reads, strict=True))
                  + [(r, rb) for r, rb, _ in table.heads],
                  box=box, extra={"rows": len(table.lines), "group": table.group},
                  claims=list(dict.fromkeys(table.claims + _claims(table.heads))))


def _caption_text(cap: Caption) -> str:
    """A caption as chunk text: what the model saw, then any words it copied off the picture."""
    visible = f"Text in the picture: {cap.visible_text.strip()}" if cap.visible_text.strip() else ""
    return " ".join(p for p in (cap.caption.strip(), visible) if p)


def _figure_reading(e: Element, captions: dict[str, Caption]) -> tuple[str, str, dict[str, Any]] | None:
    """A picture's chunk text, who read it and its extra stamps; None when it says nothing."""
    cap = captions.get(e.image) if e.image else None
    extra: dict[str, Any] = {"image": e.image, "model": "", "prompt_version": ""}
    if cap is not None:
        if cap.kind in SKIP_FIGURES:
            return None
        extra.update(model=cap.usage.model, prompt_version=cap.usage.prompt_version)
        text, read_by = _caption_text(cap), "model"
    elif e.text.strip():
        text, read_by = e.text.strip(), e.read_by
    else:
        return None
    return (text, read_by, extra) if text else None


@dataclass
class _Walk:
    """The chunker's place in the document: the open section, the paragraphs waiting to be
    joined, the table being written, and the chunks drafted so far."""
    doc_title: str
    captions: dict[str, Caption]
    confirmed: Collection[Ref]
    drafts: list[_Draft] = field(default_factory=list)
    path: list[str] = field(default_factory=lambda: ["", "", ""])
    # (ref, read_by, text) of the heading open at each level
    heads: list[tuple[Ref, str, str] | None] = field(default_factory=lambda: [None, None, None])
    units: list[_Unit] = field(default_factory=list)
    table: _Table | None = None

    def section(self) -> str:
        """The open headings, outermost first: "Bikes > Mountain"."""
        return " > ".join(p for p in self.path if p)

    def above(self) -> list[tuple[Ref, str, str]]:
        """The headings open above the current element."""
        return [h for h in self.heads if h is not None]

    def add(self, e: Element, ref: Ref) -> None:
        """Take one element of the page, in document order."""
        if e.kind == "heading":
            self.heading(e, ref)
        elif e.kind == "text":
            self.flush_table()
            if e.text.strip():
                self.units.append(_Unit(e.text.strip(), ref, e.read_by, e.box))
        elif e.kind == "table":
            self.table_part(e, ref)
        elif e.kind == "figure":
            self.figure(e, ref)

    def heading(self, e: Element, ref: Ref) -> None:
        """Close what is open and make this heading the section at its level."""
        self.flush_text()
        self.flush_table()
        level = min(max(e.level or 1, 1), 3)
        self.path[level - 1] = e.text.strip()
        self.heads[level - 1] = (ref, e.read_by, e.text)
        for i in range(level, 3):
            self.path[i] = ""
            self.heads[i] = None

    def flush_text(self) -> None:
        """Draft the waiting paragraphs as text chunks, cut at paragraph or sentence ends."""
        if not self.units:
            return
        sec = self.section()
        for group in _groups_of(_split_long(self.units)):
            self.drafts.append(self._text_draft(group, sec))
        self.units.clear()

    def _text_draft(self, group: list[_Unit], sec: str) -> _Draft:
        """One run of paragraphs as a text chunk, with the headings above it."""
        (page, idx), box = group[0].ref, group[0].box
        up = self.above()
        return _Draft(base=f"p{page}:t{idx}", kind="text", section=sec,
                      title=_title(self.doc_title, page, sec), text="\n\n".join(u.text for u in group),
                      refs=list(dict.fromkeys(u.ref for u in group)),
                      reads=[(u.ref, u.read_by) for u in group] + [(r, rb) for r, rb, _ in up],
                      box=box, claims=_claims([(u.ref, u.read_by, u.text) for u in group] + up))

    def flush_table(self) -> None:
        """Draft the open chunk of the table being written, if it has rows."""
        table = self.table
        if table is None:
            return
        if table.lines and table.first is not None:
            self.drafts.append(_table_draft(table, self.doc_title))
        table.lines, table.refs, table.reads, table.claims, table.first = [], [], [], [], None

    def table_part(self, e: Element, ref: Ref) -> None:
        """Start a table, or continue the open one, and write its rows."""
        self.flush_text()
        header = [str(h).strip() for h in e.header]
        ok = e.read_by == "code" or ref in self.confirmed
        table = self.table
        if e.continued and table is not None:
            self._continue_table(table, e, header, ok)
        else:
            self.flush_table()
            table = _Table(title=e.text.strip().rstrip("."), header=header,
                           section=self.section(), heads=self.above())
            self.table = table
        self.add_rows(e, ref)
        table.ok = ok if table.lines else None

    def _continue_table(self, table: _Table, e: Element, header: list[str], ok: bool) -> None:
        """Carry the open table over a page break, starting a new chunk where the verdict or
        the header changes."""
        # The describe layer splits a table whose rows were not all confirmed into two parts,
        # the second "continued". Rows with another verdict start a new chunk, so one bad digit
        # quarantines its own rows, not the whole table.
        if table.lines and table.ok is not None and table.ok != ok:
            self.flush_table()
        if e.text.strip():
            table.title = table.title or e.text.strip().rstrip(".")
        if header and header != table.header:
            self.flush_table()
            table.header = header

    def add_rows(self, e: Element, ref: Ref) -> None:
        """Write each row of ``e`` as a sentence; a group row starts a new labelled chunk."""
        table = self.table
        assert table is not None
        for row in e.rows:
            if not any(str(c).strip() for c in row):
                continue
            if _is_group(row):
                self.flush_table()
                table.group = next(str(c).strip() for c in row if str(c).strip())
                continue
            limit = MAX_TABLE_ROWS if table.group else TABLE_ROWS
            if len(table.lines) >= limit:
                self.flush_table()
            if table.first is None:
                table.first = (ref, e.box)
            line = _row_sentence(table.header, row)
            table.lines.append(line)
            table.refs.append(ref)
            table.reads.append(e.read_by)
            # The title and the group travel with every row, so their digits are the row's too.
            table.claims += _claims([(ref, e.read_by, f"{line} {table.title} {table.group or ''}")])

    def figure(self, e: Element, ref: Ref) -> None:
        """Draft a picture's chunk from its caption (or the parser's own text)."""
        self.flush_text()
        self.flush_table()
        reading = _figure_reading(e, self.captions)
        if reading is None:
            return
        text, read_by, extra = reading
        page, idx = ref
        sec = self.section()
        up = self.above()
        self.drafts.append(_Draft(base=f"p{page}:fig{idx}", kind="figure", section=sec,
                                  title=_title(self.doc_title, page, sec, "picture"), text=text,
                                  refs=[ref], reads=[(ref, read_by)] + [(r, rb) for r, rb, _ in up],
                                  box=e.box, extra=extra, read_by=read_by,
                                  claims=_claims([(ref, read_by, text)] + up)))


def chunk(doc: ParsedDoc, captions: dict[str, Caption] | None = None, *, title: str,
          stamps: Stamps | None = None) -> list[Chunk]:
    """Every chunk of ``doc``, in document order, stamped (see the module docstring)."""
    stamps = stamps or Stamps()
    walk = _Walk(doc_title=title, captions=captions or {}, confirmed=stamps.confirmed)
    skip = furniture(doc)
    for page in doc.pages:
        for idx, e in enumerate(page.elements):
            if e.kind in ("heading", "text") and _norm_furniture(e.text) in skip:
                continue
            walk.add(e, (page.number, idx))
    walk.flush_text()
    walk.flush_table()
    return _finish(doc, walk.drafts, stamps)


def _finish(doc: ParsedDoc, drafts: list[_Draft], stamps: Stamps) -> list[Chunk]:
    """The drafts as chunks: final ids (a part number when one element made several) and stamps."""
    count: dict[str, int] = {}
    for d in drafts:
        count[d.base] = count.get(d.base, 0) + 1
    seen_part: dict[str, int] = {}
    out: list[Chunk] = []
    ids: set[str] = set()
    for d in drafts:
        cid = f"doc:{doc.doc_id}:{d.base}"
        if count[d.base] > 1:
            seen_part[d.base] = seen_part.get(d.base, 0) + 1
            cid += f":{seen_part[d.base]}"
        if cid in ids:
            raise ValueError(f"duplicate chunk id {cid!r}")
        ids.add(cid)
        found = stamps.mentions(f"{d.title} {d.text}") if stamps.mentions else {}
        named = {col: sorted(set(map(str, vals))) for col, vals in sorted(found.items()) if vals}
        entities = {col: vals[0] for col, vals in named.items() if len(vals) == 1}
        read_by = d.read_by or _weakest(r for _, r in d.reads)
        pages = sorted({p for p, _ in d.refs})
        meta: dict[str, Any] = {
            "doc": doc.doc_id, "doc_sha": doc.sha256, "page": pages[0], "pages": pages,
            "kind": d.kind, "section": d.section, "box": list(d.box) if d.box else None,
            "readers": list(stamps.readers), "parser": doc.parser, "read_by": read_by,
            # Only a number that pixels gave needs a second source; letters from the file are
            # facts, and words without a digit claim no number.
            "confirmed": all(ref in stamps.confirmed for ref in d.claims),
            "mentions": named, **d.extra}
        out.append(Chunk(id=cid, source=SOURCE, title=d.title, text=d.text, entities=entities,
                         meta=meta))
    return out
