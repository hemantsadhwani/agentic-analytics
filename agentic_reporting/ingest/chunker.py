"""Parsed document -> stamped chunks, for the RAG index (ADR-0038). No LLM, no network.

    chunks = chunk(doc, captions, title="Price list", mentions=value_index.mentions)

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
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.documents import Chunk
from agentic_reporting.ingest.model import EVERYONE, SOURCE, Caption, Element, ParsedDoc, ReadBy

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


def chunk(doc: ParsedDoc, captions: dict[str, Caption] | None = None, *, title: str,
          readers: list[str] | None = None,
          mentions: Callable[[str], dict[str, list[str]]] | None = None,
          confirmed: set[tuple[int, int]] | None = None) -> list[Chunk]:
    """Every chunk of ``doc``, in document order, stamped (see the module docstring).

    ``mentions(text)`` names the warehouse values in a text (``{"Table.Column": [values]}``);
    ``confirmed`` holds the ``(page, element index)`` whose numbers a second read confirmed."""
    captions = captions or {}
    readers = list(readers) if readers is not None else [EVERYONE]
    confirmed = confirmed or set()
    skip = furniture(doc)
    drafts: list[_Draft] = []
    path: list[str] = ["", "", ""]
    heads: list[tuple[Ref, str, str] | None] = [None, None, None]   # (ref, read_by, text) per level
    text_units: list[tuple[str, Ref, ReadBy, Any]] = []     # text, ref, read_by, box
    table: _Table | None = None

    def section() -> str:
        return " > ".join(p for p in path if p)

    def above() -> list[tuple[Ref, str, str]]:
        return [h for h in heads if h is not None]

    def flush_text() -> None:
        if not text_units:
            return
        sec = section()
        units: list[tuple[str, Ref, ReadBy, Any]] = []
        for text, ref, rb, box in text_units:
            if len(text) <= MAX_TEXT_CHARS:
                units.append((text, ref, rb, box))
            else:
                units += [(piece, ref, rb, box) for piece in _sentences(text)]
        groups: list[list[tuple[str, Ref, ReadBy, Any]]] = []
        cur: list[tuple[str, Ref, ReadBy, Any]] = []
        for u in units:
            if cur and len("\n\n".join(x[0] for x in cur)) + 2 + len(u[0]) > MAX_TEXT_CHARS:
                groups.append(cur)
                cur = []
            cur.append(u)
        if cur:
            groups.append(cur)
        for g in groups:
            (page, idx), box = g[0][1], g[0][3]
            refs = list(dict.fromkeys(u[1] for u in g))
            up = above()
            drafts.append(_Draft(base=f"p{page}:t{idx}", kind="text", section=sec,
                                 title=_title(title, page, sec), text="\n\n".join(u[0] for u in g),
                                 refs=refs,
                                 reads=[(u[1], u[2]) for u in g] + [(r, rb) for r, rb, _ in up],
                                 box=box, claims=_claims([(u[1], u[2], u[0]) for u in g] + up)))
        text_units.clear()

    def flush_table() -> None:
        if table is None:
            return
        if not table.lines or table.first is None:
            table.lines, table.refs, table.reads, table.claims, table.first = [], [], [], [], None
            return
        (page, idx), box = table.first
        head = " ".join(p for p in (f"Table: {table.title}." if table.title else "",
                                    f"Group: {table.group}." if table.group else "") if p)
        text = "\n".join(([head] if head else []) + table.lines)
        drafts.append(_Draft(base=f"p{page}:tb{idx}", kind="table", section=table.section,
                             title=_title(title, page, table.section,
                                          f"table {table.title}" if table.title else "table"),
                             text=text, refs=list(dict.fromkeys(table.refs)),
                             reads=list(zip(table.refs, table.reads, strict=True))
                             + [(r, rb) for r, rb, _ in table.heads],
                             box=box, extra={"rows": len(table.lines), "group": table.group},
                             claims=list(dict.fromkeys(table.claims + _claims(table.heads)))))
        table.lines, table.refs, table.reads, table.claims, table.first = [], [], [], [], None

    def add_rows(e: Element, ref: Ref) -> None:
        assert table is not None
        for row in e.rows:
            if not any(str(c).strip() for c in row):
                continue
            if _is_group(row):
                flush_table()
                table.group = next(str(c).strip() for c in row if str(c).strip())
                continue
            limit = MAX_TABLE_ROWS if table.group else TABLE_ROWS
            if len(table.lines) >= limit:
                flush_table()
            if table.first is None:
                table.first = (ref, e.box)
            line = _row_sentence(table.header, row)
            table.lines.append(line)
            table.refs.append(ref)
            table.reads.append(e.read_by)
            # The title and the group travel with every row, so their digits are the row's too.
            table.claims += _claims([(ref, e.read_by, f"{line} {table.title} {table.group or ''}")])

    for page in doc.pages:
        for idx, e in enumerate(page.elements):
            ref = (page.number, idx)
            if e.kind in ("heading", "text") and _norm_furniture(e.text) in skip:
                continue
            if e.kind == "heading":
                flush_text()
                flush_table()
                level = min(max(e.level or 1, 1), 3)
                path[level - 1] = e.text.strip()
                heads[level - 1] = (ref, e.read_by, e.text)
                for i in range(level, 3):
                    path[i] = ""
                    heads[i] = None
            elif e.kind == "text":
                flush_table()
                if e.text.strip():
                    text_units.append((e.text.strip(), ref, e.read_by, e.box))
            elif e.kind == "table":
                flush_text()
                header = [str(h).strip() for h in e.header]
                ok = e.read_by == "code" or ref in confirmed
                if e.continued and table is not None:
                    # The describe layer splits a table whose rows were not all confirmed into
                    # two parts, the second "continued". Rows with another verdict start a new
                    # chunk, so one bad digit quarantines its own rows, not the whole table.
                    if table.lines and table.ok is not None and table.ok != ok:
                        flush_table()
                    if e.text.strip():
                        table.title = table.title or e.text.strip().rstrip(".")
                    if header and header != table.header:
                        flush_table()
                        table.header = header
                else:
                    flush_table()
                    table = _Table(title=e.text.strip().rstrip("."), header=header, section=section(),
                                   heads=above())
                add_rows(e, ref)
                table.ok = ok if table.lines else None
            elif e.kind == "figure":
                flush_text()
                flush_table()
                cap = captions.get(e.image) if e.image else None
                extra: dict[str, Any] = {"image": e.image, "model": "", "prompt_version": ""}
                read_by: str | None
                if cap is not None:
                    if cap.kind in SKIP_FIGURES:
                        continue
                    text = " ".join(p for p in (
                        cap.caption.strip(),
                        f"Text in the picture: {cap.visible_text.strip()}" if cap.visible_text.strip()
                        else "") if p)
                    extra.update(model=cap.usage.model, prompt_version=cap.usage.prompt_version)
                    read_by = "model"
                elif e.text.strip():
                    text, read_by = e.text.strip(), e.read_by
                else:
                    continue
                if not text:
                    continue
                sec = section()
                up = above()
                drafts.append(_Draft(base=f"p{page.number}:fig{idx}", kind="figure", section=sec,
                                     title=_title(title, page.number, sec, "picture"), text=text,
                                     refs=[ref], reads=[(ref, read_by)] + [(r, rb) for r, rb, _ in up],
                                     box=e.box, extra=extra, read_by=read_by,
                                     claims=_claims([(ref, read_by, text)] + up)))
    flush_text()
    flush_table()
    return _finish(doc, drafts, readers=readers, mentions=mentions, confirmed=confirmed)


def _finish(doc: ParsedDoc, drafts: list[_Draft], *, readers: list[str],
            mentions: Callable[[str], dict[str, list[str]]] | None,
            confirmed: set[tuple[int, int]]) -> list[Chunk]:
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
        found = mentions(f"{d.title} {d.text}") if mentions else {}
        named = {col: sorted(set(map(str, vals))) for col, vals in sorted(found.items()) if vals}
        entities = {col: vals[0] for col, vals in named.items() if len(vals) == 1}
        read_by = d.read_by or _weakest(r for _, r in d.reads)
        pages = sorted({p for p, _ in d.refs})
        meta: dict[str, Any] = {
            "doc": doc.doc_id, "doc_sha": doc.sha256, "page": pages[0], "pages": pages,
            "kind": d.kind, "section": d.section, "box": list(d.box) if d.box else None,
            "readers": list(readers), "parser": doc.parser, "read_by": read_by,
            # Only a number that pixels gave needs a second source; letters from the file are
            # facts, and words without a digit claim no number.
            "confirmed": all(ref in confirmed for ref in d.claims),
            "mentions": named, **d.extra}
        out.append(Chunk(id=cid, source=SOURCE, title=d.title, text=d.text, entities=entities,
                         meta=meta))
    return out
