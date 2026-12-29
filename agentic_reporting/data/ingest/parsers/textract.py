"""Amazon Textract as a parser (ADR-0038): start a document analysis, poll it, map its blocks.

    parser = TextractParser(region="ap-south-1")
    token = parser.start(pdf, "price-list", Source("aref-dev-docs", "incoming/price_list.pdf"))
    result = parser.result(token, pdf, "price-list")         # None while the job runs

Textract reads the file from S3 (``StartDocumentAnalysis`` with ``TABLES`` and ``LAYOUT``) and
hands back blocks: one per page, line, word, table, cell and layout region. ``from_blocks`` turns
them into the same ``ParsedDoc`` our own parser returns, so the three parsers can be measured on
the same pages. It is pure: the bench runs it on the outputs saved in ``eval/results/ingest_raw/``
without paying for the calls again.

**How the blocks become elements.**

* The layout blocks of a page come in reading order, so they give the order. A title is a level 1
  heading, a section header a level 2 heading. Text, lists, headers and footers are text: page
  furniture is removed later by the chunker, which looks for lines repeated on most pages. A bare
  page number is dropped.
* A table takes the place of the layout region that holds it (matched by box overlap). Its cells
  give the grid. A row whose cells Textract marks ``TABLE_SECTION_TITLE``, or a merged cell that
  spans the row, is a group row: ``[title, "", "", ...]``. The lines inside a table are not
  emitted again as text.
* A figure is a box. Textract writes no caption, so it has no text; the PNG is cropped from OUR
  rendering of the page, so every parser hands the describe layer the same picture.

**Who read it.** Textract reads pixels, even on a born-digital page, so every element is
``read_by`` ``ocr``. The describe layer confirms its numbers against the file's own text layer.

**Price.** ``price_per_page`` defaults to 0.019 USD: the Mumbai list price read on 16 Dec 2026,
0.015 for tables plus 0.004 for layout, per page.

The helpers at the bottom (``Draft``, ``assemble``, ``to_box``, ``squash``) are shared with the
Data Automation adapter (``parsers.bda``), so both build pages, figures and continued tables the
same way. ``boto3`` is imported only when no client is given, so tests and laptops never need it.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.ingest.model import Box, Element, Page, ParsedDoc, ParseResult, sha256
from agentic_reporting.data.ingest.parsers import ParseFailed, Source
from agentic_reporting.data.ingest.pdfpages import (
    crop,
    page_count,
    page_hash,
    page_kind,
    page_size,
    render_page,
)

TEXT_BLOCKS = {"LAYOUT_TEXT", "LAYOUT_HEADER", "LAYOUT_FOOTER", "LAYOUT_KEY_VALUE", "LAYOUT_LIST"}
FURNITURE_BLOCKS = {"LAYOUT_HEADER", "LAYOUT_FOOTER", "LAYOUT_PAGE_NUMBER"}
HEADING_LEVEL = {"LAYOUT_TITLE": 1, "LAYOUT_SECTION_HEADER": 2}
MATCH_SHARE = 0.5          # a table belongs to the layout region that covers half of it or more
Block = dict[str, Any]


class TextractParser:
    name = "textract@1"

    def __init__(self, region: str | None = None, client: Any = None,
                 features: Iterable[str] = ("TABLES", "LAYOUT"), price_per_page: float = 0.019,
                 *, clock: Callable[[], float] = time.time) -> None:
        self.region = region
        self._client = client
        self.features = list(features)
        self.price_per_page = price_per_page
        self.clock = clock

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                import boto3
            except ImportError as e:   # pragma: no cover
                raise ParseFailed("boto3 is not installed: pip install -e '.[ingest]'") from e
            self._client = boto3.client("textract", region_name=self.region)
        return self._client

    def start(self, pdf: bytes, doc_id: str, source: Source | None = None) -> str:
        if source is None:
            raise ParseFailed("Textract reads the file from S3: give the parser its Source")
        out = self.client.start_document_analysis(
            DocumentLocation={"S3Object": {"Bucket": source.bucket, "Name": source.key}},
            FeatureTypes=self.features,
            ClientRequestToken=request_token(pdf, doc_id))
        return json.dumps({"job": out["JobId"], "t": self.clock()})

    def result(self, token: str, pdf: bytes, doc_id: str) -> ParseResult | None:
        state = json.loads(token)
        page = self.client.get_document_analysis(JobId=state["job"], MaxResults=1000)
        status = page.get("JobStatus")
        if status == "IN_PROGRESS":
            return None
        reason = page.get("StatusMessage") or "no reason"
        if status == "FAILED":
            raise ParseFailed(f"Textract job {state['job']} failed: {reason}")
        if status not in ("SUCCEEDED", "PARTIAL_SUCCESS"):
            raise ParseFailed(f"Textract job {state['job']}: unexpected status {status!r}")
        notes: list[str] = []
        if status == "PARTIAL_SUCCESS":
            notes.append(f"Textract finished with PARTIAL_SUCCESS: {reason}")
        blocks = list(page.get("Blocks", []))
        warnings = list(page.get("Warnings") or [])
        while page.get("NextToken"):
            page = self.client.get_document_analysis(JobId=state["job"], MaxResults=1000,
                                                     NextToken=page["NextToken"])
            blocks += page.get("Blocks", [])
            warnings += page.get("Warnings") or []
        for w in warnings:
            notes.append(f"Textract warning {w.get('ErrorCode')}: pages {w.get('Pages')}")
        return self.from_blocks(blocks, pdf, doc_id, seconds=self.clock() - float(state["t"]), notes=notes)

    def from_blocks(self, blocks: list[dict[str, Any]], pdf: bytes, doc_id: str, *,
                    seconds: float = 0.0, notes: list[str] | None = None) -> ParseResult:
        """Textract's blocks (every page) as a ``ParseResult``. Pure: no call, no clock."""
        notes = list(notes or [])
        by_id = {b["Id"]: b for b in blocks}
        pages: dict[int, list[dict[str, Any]]] = {}
        for b in blocks:
            if b.get("BlockType") != "PAGE":
                pages.setdefault(int(b.get("Page", 1)), []).append(b)
        drafts = {n: _page_drafts(n, page_blocks, by_id, notes) for n, page_blocks in sorted(pages.items())}
        return assemble(pdf, doc_id, drafts, ParseRun(self.name, self.price_per_page, seconds, notes))


def request_token(pdf: bytes, doc_id: str) -> str:
    """The same file under the same id is the same job: Textract returns the first job again
    instead of starting (and billing) a second one. At most 64 of ``[a-zA-Z0-9-_]``."""
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", doc_id).strip("-")[:31] or "doc"
    return f"{slug}-{hashlib.sha256(pdf).hexdigest()[:32]}"


# ---------------------------------------------------------------- one page of blocks

def _kids(b: dict[str, Any], by_id: dict[str, dict[str, Any]], kind: str = "CHILD") -> list[dict[str, Any]]:
    return [by_id[i] for r in b.get("Relationships") or [] if r.get("Type") == kind
            for i in r.get("Ids", []) if i in by_id]


def _words(b: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> list[str]:
    """Ids of the WORD blocks under a block (through its lines, if it has lines)."""
    out: list[str] = []
    for k in _kids(b, by_id):
        if k["BlockType"] == "WORD":
            out.append(k["Id"])
        elif k["BlockType"] == "LINE":
            out += [w["Id"] for w in _kids(k, by_id) if w["BlockType"] == "WORD"]
    return out


def _text(b: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    return squash(" ".join(k.get("Text", "") for k in _kids(b, by_id) if k["BlockType"] in ("WORD", "LINE")))


def _lines(b: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [k for k in _kids(b, by_id) if k["BlockType"] == "LINE"]


def _bbox(b: dict[str, Any]) -> Box | None:
    bb = (b.get("Geometry") or {}).get("BoundingBox")
    if not bb:
        return None
    return to_box(bb["Left"], bb["Top"], bb["Width"], bb["Height"])


def _line_text(lines: list[Block]) -> str:
    """The lines' text joined, whitespace collapsed."""
    return squash(" ".join(ln.get("Text", "") for ln in lines))


@dataclass
class _PageRead:
    """One page of blocks, what is known about them, and the drafts made so far."""
    number: int
    blocks: list[Block]
    by_id: dict[str, Block]
    notes: list[str]
    tables: list[Block] = field(default_factory=list)
    table_words: set[str] = field(default_factory=set)         # word ids inside a table cell
    homes: dict[str, list[Block]] = field(default_factory=dict)   # layout table id -> its TABLEs
    kv: list[tuple[set[str], str, str]] = field(default_factory=list)
    out: list[Draft] = field(default_factory=list)
    placed: set[str] = field(default_factory=set)              # TABLE ids already drafted
    covered: set[str] = field(default_factory=set)             # lines some layout block spoke for
    hidden_lines: int = 0
    hidden_blocks: int = 0


def _page_drafts(n: int, blocks: list[Block], by_id: dict[str, Block], notes: list[str]) -> list[Draft]:
    """One page's elements in reading order: the layout blocks first, then any table or line
    no layout block spoke for, placed by its position."""
    page = _PageRead(n, blocks, by_id, notes)
    page.tables = [b for b in blocks if b["BlockType"] == "TABLE"]
    layout = [b for b in blocks if b["BlockType"].startswith("LAYOUT_")]
    page.table_words = {w for t in page.tables for c in _kids(t, by_id) if c["BlockType"] == "CELL"
                        for w in _words(c, by_id)}
    # The items of a list are layout blocks too; the list speaks for them.
    in_list = {k["Id"] for b in layout if b["BlockType"] == "LAYOUT_LIST" for k in _kids(b, by_id)}
    page.homes = _match_tables(page.tables, [b for b in layout if b["BlockType"] == "LAYOUT_TABLE"])
    page.kv = _key_values(blocks, by_id)
    for b in layout:
        if b["Id"] not in in_list:
            _layout_block(page, b)
    if page.hidden_lines:
        notes.append(f"page {n}: {page.hidden_lines} lines read inside {page.hidden_blocks} figure(s) "
                     "were not kept (a Textract figure carries no text; the describe layer reads pictures)")
    _place_leftovers(page)
    return page.out


def _layout_block(page: _PageRead, b: Block) -> None:
    """Draft one layout block: a table region, a figure, a heading or text."""
    kind = b["BlockType"]
    lines = _lines(b, page.by_id)
    page.covered |= {ln["Id"] for ln in lines}
    if kind == "LAYOUT_LIST":
        page.covered |= {ln["Id"] for item in _kids(b, page.by_id) for ln in _lines(item, page.by_id)}
    if kind == "LAYOUT_TABLE":
        _layout_table(page, b, lines)
    elif kind == "LAYOUT_FIGURE":
        page.hidden_lines += len(lines)
        page.hidden_blocks += 1 if lines else 0
        page.out.append(Draft(Element(kind="figure", page=page.number, box=_bbox(b), read_by="ocr")))
    elif kind != "LAYOUT_PAGE_NUMBER":
        words = [w for ln in lines for w in _words(ln, page.by_id)]
        if words and all(w in page.table_words for w in words):
            return                                # the table already holds these lines
        draft = _layout_text(page, b, lines)
        if draft is not None:
            page.out.append(draft)


def _layout_table(page: _PageRead, b: Block, lines: list[Block]) -> None:
    """The TABLE blocks a layout table region holds, or its lines as text when it holds none."""
    mine = page.homes.get(b["Id"], [])
    if not mine:
        text = _line_text(lines)
        if text:
            page.out.append(Draft(Element(kind="text", page=page.number, box=_bbox(b), text=text,
                                          read_by="ocr")))
            page.notes.append(f"page {page.number}: a layout table had no TABLE block; "
                              "its lines were kept as text")
        return
    for t in mine:
        page.out.append(Draft(_table(page.number, t, page.by_id, page.notes)))
        page.placed.add(t["Id"])


def _layout_text(page: _PageRead, b: Block, lines: list[Block]) -> Draft | None:
    """A heading, list, key-value or text block as one element; None when it holds no text."""
    kind = b["BlockType"]
    box = _bbox(b)
    if kind in HEADING_LEVEL:
        text = _line_text(lines)
        if not text:
            return None
        return Draft(Element(kind="heading", page=page.number, box=box, text=text,
                             level=HEADING_LEVEL[kind], read_by="ocr"))
    if kind == "LAYOUT_LIST":
        items = [_line_text(_lines(item, page.by_id)) for item in _kids(b, page.by_id)]
        text = "\n".join(i for i in items if i)
    elif kind == "LAYOUT_KEY_VALUE":
        text = _key_value_text(lines, page.by_id, page.kv)
    else:
        text = _line_text(lines)
        if kind not in TEXT_BLOCKS:
            page.notes.append(f"page {page.number}: unknown layout block {kind} kept as text")
    if not text:
        return None
    return Draft(Element(kind="text", page=page.number, box=box, text=text, read_by="ocr"),
                 furniture=kind in FURNITURE_BLOCKS)


def _place_leftovers(page: _PageRead) -> None:
    """Tables and lines no layout block spoke for, each placed by its position on the page."""
    n = page.number
    for t in page.tables:
        if t["Id"] not in page.placed:
            _insert_by_top(page.out, Draft(_table(n, t, page.by_id, page.notes)))
            page.notes.append(f"page {n}: a TABLE block matched no layout block; placed by its position")
    loose = [ln for ln in page.blocks if ln["BlockType"] == "LINE" and ln["Id"] not in page.covered
             and not all(w in page.table_words for w in _words(ln, page.by_id))]
    for ln in loose:
        text = squash(ln.get("Text", ""))
        if text:
            _insert_by_top(page.out, Draft(Element(kind="text", page=n, box=_bbox(ln), text=text,
                                                   read_by="ocr")))
    if loose:
        page.notes.append(f"page {n}: {len(loose)} line(s) belonged to no layout block; "
                          "placed by their position")


def _insert_by_top(out: list[Draft], draft: Draft) -> None:
    top = draft.element.box[1] if draft.element.box else 1.0
    for i, d in enumerate(out):
        if d.element.box is not None and d.element.box[1] > top and not d.furniture:
            out.insert(i, draft)
            return
    at = len(out)
    while at and out[at - 1].furniture:
        at -= 1
    out.insert(at, draft)


def _overlap(a: Box | None, b: Box | None) -> float:
    """The share of ``a`` that lies inside ``b``."""
    if a is None or b is None:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    area = (a[2] - a[0]) * (a[3] - a[1])
    return max(w, 0.0) * max(h, 0.0) / area if area > 0 else 0.0


def _match_tables(tables: list[Block], regions: list[Block]) -> dict[str, list[Block]]:
    """Each TABLE under the LAYOUT_TABLE region that covers most of it (at least half)."""
    homes: dict[str, list[Block]] = {}
    for t in tables:
        scored = [(_overlap(_bbox(t), _bbox(r)), r["Id"]) for r in regions]
        best = max(scored, default=(0.0, ""))
        if best[0] >= MATCH_SHARE:
            homes.setdefault(best[1], []).append(t)
    for found in homes.values():
        found.sort(key=lambda t: (_bbox(t) or (0, 0, 0, 0))[1])
    return homes


def _key_values(blocks: list[Block], by_id: dict[str, Block]) -> list[tuple[set[str], str, str]]:
    """(key word ids, key, value) for each KEY_VALUE_SET pair, when the FORMS feature ran."""
    out = []
    for b in blocks:
        if b["BlockType"] != "KEY_VALUE_SET" or "KEY" not in (b.get("EntityTypes") or []):
            continue
        key_words = [k for k in _kids(b, by_id) if k["BlockType"] == "WORD"]
        value = " ".join(_text(v, by_id) for v in _kids(b, by_id, "VALUE"))
        out.append(({w["Id"] for w in key_words}, squash(" ".join(w.get("Text", "") for w in key_words)),
                    squash(value)))
    return out


def _key_value_text(lines: list[dict[str, Any]], by_id: dict[str, dict[str, Any]],
                    kv: list[tuple[set[str], str, str]]) -> str:
    words = {w for ln in lines for w in _words(ln, by_id)}
    pairs = [f"{k}: {v}" for ids, k, v in kv if ids and ids <= words]
    if pairs:
        return "\n".join(pairs)
    return "\n".join(squash(ln.get("Text", "")) for ln in lines if squash(ln.get("Text", "")))


def _grid(cells: list[Block], n_rows: int, n_cols: int,
          by_id: dict[str, Block]) -> tuple[list[list[str]], list[list[set[str]]]]:
    """The cells' text by row and column, and each cell's entity tags."""
    grid = [[""] * n_cols for _ in range(n_rows)]
    tags: list[list[set[str]]] = [[set() for _ in range(n_cols)] for _ in range(n_rows)]
    for c in cells:
        r, k = c["RowIndex"] - 1, c["ColumnIndex"] - 1
        grid[r][k] = _text(c, by_id)
        tags[r][k] = set(c.get("EntityTypes") or [])
    return grid, tags


def _merge_cells(merged: list[Block], grid: list[list[str]], n_rows: int, n_cols: int) -> set[int]:
    """Join each merged cell's text into its first cell; returns the rows one merged cell spans
    from side to side (group rows)."""
    group_rows: set[int] = set()
    for m in merged:
        r, k = m["RowIndex"] - 1, m["ColumnIndex"] - 1
        span_r, span_c = m.get("RowSpan", 1), m.get("ColumnSpan", 1)
        inside = [(r + i, k + j) for i in range(span_r) for j in range(span_c)
                  if r + i < n_rows and k + j < n_cols]
        text = squash(" ".join(grid[row][col] for row, col in inside))
        for row, col in inside:
            grid[row][col] = ""
        grid[r][k] = text
        if span_c == n_cols:
            group_rows.add(r)
    return group_rows


def _body_rows(grid: list[list[str]], tags: list[list[set[str]]], header_rows: list[int],
               group_rows: set[int]) -> tuple[list[list[str]], int]:
    """The rows under the header, a group row as ``[title, "", ...]``; and how many empty rows
    were dropped."""
    rows: list[list[str]] = []
    empty = 0
    for r, row in enumerate(grid):
        if r in header_rows:
            continue
        if r in group_rows or (row and all("TABLE_SECTION_TITLE" in s for s in tags[r])):
            row = [squash(" ".join(x for x in row if x))] + [""] * (len(row) - 1)
        if not any(row):
            empty += 1
            continue
        rows.append(list(row))
    return rows, empty


def _table(n: int, t: dict[str, Any], by_id: dict[str, dict[str, Any]], notes: list[str]) -> Element:
    cells = [c for c in _kids(t, by_id) if c["BlockType"] == "CELL"]
    n_rows = max((c["RowIndex"] + c.get("RowSpan", 1) - 1 for c in cells), default=0)
    n_cols = max((c["ColumnIndex"] + c.get("ColumnSpan", 1) - 1 for c in cells), default=0)
    grid, tags = _grid(cells, n_rows, n_cols, by_id)
    group_rows = _merge_cells(_kids(t, by_id, "MERGED_CELL"), grid, n_rows, n_cols)
    header_rows = [r for r in range(n_rows) if any("COLUMN_HEADER" in s for s in tags[r])]
    header = [squash(" ".join(grid[r][k] for r in header_rows)) for k in range(n_cols)] if header_rows else []
    rows, empty = _body_rows(grid, tags, header_rows, group_rows)
    if empty:
        notes.append(f"page {n}: {empty} empty table row(s) dropped")
    title = " ".join(_text(x, by_id) for x in _kids(t, by_id, "TABLE_TITLE"))
    return Element(kind="table", page=n, box=_bbox(t), text=squash(title), header=header, rows=rows,
                   read_by="ocr")


# ---------------------------------------------------------------- shared with parsers.bda

@dataclass
class Draft:
    """One element before the pages are put together, and whether it is page furniture (a
    header, footer or page number), which the continued-table rule looks past."""
    element: Element
    furniture: bool = False


def squash(text: str) -> str:
    """Whitespace collapsed to single spaces."""
    return re.sub(r"\s+", " ", text or "").strip()


def to_box(left: float, top: float, width: float, height: float) -> Box:
    """A service's (left, top, width, height) as our (x0, top, x1, bottom), clamped and rounded."""
    def clamp(v: float) -> float:
        return round(min(max(float(v), 0.0), 1.0), 4)
    return (clamp(left), clamp(top), clamp(left + width), clamp(top + height))


def decide_continued(pages: list[list[Draft]], notes: list[str]) -> None:
    """A table that opens a page continues the table that ended the page before when the headers
    agree, exactly as our own parser decides. A header row repeated as the first body row is
    dropped. A part with no header of its own takes the previous one when the column count
    agrees (noted)."""
    for number, (prev, cur) in enumerate(zip(pages, pages[1:], strict=False), start=2):
        before = [d.element for d in prev if not d.furniture]
        after = [d.element for d in cur if not d.furniture]
        if not before or not after or before[-1].kind != "table" or after[0].kind != "table":
            continue
        last, first = before[-1], after[0]
        if not last.header:
            continue
        if first.header == last.header:
            first.continued = True
            if first.rows and first.rows[0] == first.header:
                first.rows = first.rows[1:]
        elif not first.header and first.rows and first.rows[0] == last.header:
            first.continued, first.header, first.rows = True, list(last.header), first.rows[1:]
        elif not first.header and first.rows and len(first.rows[0]) == len(last.header):
            first.continued, first.header = True, list(last.header)
            notes.append(f"page {number}: a table continued without repeating its header")


@dataclass(frozen=True)
class ParseRun:
    """What ``assemble`` stamps on the document: the parser's name, its price per page, how long
    the job took, and the notes so far (``assemble`` adds its own)."""
    parser: str
    price_per_page: float
    seconds: float
    notes: list[str]


def assemble(pdf: bytes, doc_id: str, drafts: dict[int, list[Draft]], run: ParseRun) -> ParseResult:
    """Pages from drafts: one ``Page`` per page of the PDF (even an empty one), continued tables
    decided, every figure cropped from our own rendering of its page (each page rendered once)."""
    notes = run.notes
    count = page_count(pdf)
    stray = sorted(p for p in drafts if not 1 <= p <= count)
    if stray:
        notes.append(f"pages {stray} are not in the {count}-page PDF; their elements were dropped")
    ordered = [drafts.get(p, []) for p in range(1, count + 1)]
    decide_continued(ordered, notes)
    images: dict[str, bytes] = {}
    pages: list[Page] = []
    for number, page_drafts in enumerate(ordered, start=1):
        rendered: bytes | None = None
        elements: list[Element] = []
        for d in page_drafts:
            e = d.element
            if e.kind == "figure":
                if e.box is None:
                    notes.append(f"page {number}: a figure without a box has no picture")
                else:
                    if rendered is None:
                        rendered = render_page(pdf, number)
                    png = crop(rendered, e.box)
                    e.image = sha256(png)
                    images[e.image] = png
            elements.append(e)
        width, height = page_size(pdf, number)
        pages.append(Page(number=number, kind=page_kind(pdf, number), width=width, height=height,
                          hash=page_hash(pdf, number), elements=elements))
    doc = ParsedDoc(doc_id=doc_id, sha256=sha256(pdf), parser=run.parser, pages=pages,
                    cost_usd=count * run.price_per_page, seconds=max(run.seconds, 0.0), notes=notes)
    return ParseResult(doc=doc, images=images)
