"""Our own PDF parser: pdfplumber reads letters, lines and tables; pdfium renders. ADR-0038.

    result = OwnParser().result("", pdf_bytes, "price-list")     # parses on the spot

It is pure code: no model, no network, no cost. It is measured against Amazon Textract and
Bedrock Data Automation on the same pages, so it must be honest about what it cannot do and
never guess. The rules, and why each one exists:

* **Born-digital or scan is decided once, for every parser** (``pdfpages.page_kind``). A scanned
  page gets no elements here, only its rendered picture: reading pixels is the describe layer's
  job, with a vision model and a second read.
* **Tables come from ruling lines.** A ruled table's cells are known exactly, so a row keeps its
  columns. Its first row is the header only when it looks like one (bold over a plain body, or
  words over a body with numbers). A table that opens a page right after a page that ENDED with
  a table of the same header is the same table, continued: the repeated header row is dropped
  from ``rows``, so no row is counted twice. A table under a heading is a new table.
* **A group row keeps one cell.** A model name spanning all columns of a price table is a
  sub-heading inside the table; it is written as one non-empty first cell, which is how the
  chunker recognises it.
* **Headings come from the font, never from the words.** The body size is the most common size
  of plain (not bold) text outside tables, counted by letters, leaving out lines repeated on
  most pages (a footer would otherwise outvote the body). A short line clearly larger than the
  body is a heading; so is a short bold line at body size that stands on its own. Levels follow
  size, largest first. A title used once, at the top of page 1, is level 1 and does not push
  the real sections down a level.
* **Nothing is hidden here.** Footers stay (the chunker removes page furniture by repetition).
  Tiny or white text stays as text: a planted instruction must reach the injection screen,
  and a parser that silently dropped it would hide the attack instead of catching it. Odd
  findings go to ``notes``.
* **Pictures are cropped from the rendered page**, so every image encoding (JPEG, JBIG2, masks,
  form objects) gives the same kind of PNG. Rules and bullets (under 2% of the page) are skipped.
* **Reading order is top to bottom; side by side is left to right.** Two elements are side by
  side when their vertical ranges overlap by more than half of the smaller one, so a photo and
  the table beside it come out as heading, photo, table.
* **Same bytes in, same document out** (apart from ``seconds``). Nothing depends on a clock,
  a dict order or a random seed.
"""

from __future__ import annotations

import io
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.ingest import pdfpages
from agentic_reporting.data.ingest.model import Box, Element, Page, ParsedDoc, ParseResult, sha256
from agentic_reporting.data.ingest.parsers import ParseFailed, Source

NAME = "own@1"
MIN_IMAGE_SHARE = 0.02         # a picture narrower or shorter than this share of the page is a rule
LARGER_PT = 0.5                # "clearly larger" than the body: at least this many points ...
LARGER_SHARE = 1.05            # ... and at least this factor
LINE_GAP = 0.6                 # lines of one paragraph sit at most this many font sizes apart
CAPTION_GAP_PT = 14.0          # a "Table ..." line at most this far above a table is its title
TINY_PT = 3.0                  # smaller than this is not meant to be read by a person
MAX_HEADING_CHARS = 150
MAX_HEADING_WORDS = 20
MAX_HEADING_LINES = 3
_BOLD = re.compile(r"bold|black|heavy|semibold|demibold", re.IGNORECASE)
_TABLE_CAPTION = re.compile(r"^Table\b")


# ---------------------------------------------------------------------------------- shapes

@dataclass
class _Line:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    size: float
    font: str
    color: str
    bold: bool
    letters: int
    white: bool


@dataclass
class _Para:
    lines: list[_Line]

    @property
    def text(self) -> str:
        return " ".join(ln.text for ln in self.lines)

    @property
    def first(self) -> _Line:
        return self.lines[0]

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (min(ln.x0 for ln in self.lines), self.lines[0].top,
                max(ln.x1 for ln in self.lines), self.lines[-1].bottom)

    @property
    def letters(self) -> int:
        return sum(ln.letters for ln in self.lines)


@dataclass
class _Table:
    bbox: tuple[float, float, float, float]
    cells: list[list[str]]
    header: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    title: str = ""
    continued: bool = False


@dataclass
class _Item:
    """One element of a digital page before its kind is final (a paragraph may become a heading)."""
    kind: str                                    # "para" | "table" | "figure"
    bbox: tuple[float, float, float, float]
    para: _Para | None = None
    table: _Table | None = None
    image: str | None = None
    heading: int | None = None                   # level, once decided


@dataclass
class _PageWork:
    number: int
    width: float
    height: float
    origin: tuple[float, float]
    kind: str
    items: list[_Item] = field(default_factory=list)
    image: str | None = None
    hash: str = ""


# ---------------------------------------------------------------------------------- helpers

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _furniture_key(text: str) -> str:
    """The same normalisation the chunker uses: digits removed, so "Page 3" equals "Page 4"."""
    return re.sub(r"\s+", " ", re.sub(r"\d", "", text)).strip().lower()


def _is_bold(font: str) -> bool:
    return bool(_BOLD.search(font.split("+", 1)[-1]))


def _color_key(color: Any) -> str:
    if isinstance(color, list | tuple):
        return ",".join(f"{float(c):.3f}" if isinstance(c, int | float) else str(c) for c in color)
    return str(color)


def _is_white(color: Any) -> bool:
    if not isinstance(color, list | tuple) or not color:
        return False
    if not all(isinstance(c, int | float) for c in color):
        return False
    if len(color) == 4:                                       # CMYK: white has no ink
        return all(float(c) <= 0.01 for c in color)
    return all(float(c) >= 0.99 for c in color)


def _inside(cx: float, cy: float, boxes: list[tuple[float, float, float, float]], pad: float = 1.0) -> bool:
    return any(b[0] - pad <= cx <= b[2] + pad and b[1] - pad <= cy <= b[3] + pad for b in boxes)


def _beside(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """Side by side: the vertical ranges overlap by more than half of the smaller one."""
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    smaller = max(min(a[3] - a[1], b[3] - b[1]), 0.1)
    return overlap > smaller / 2


def reading_order(items: list[Any], bbox: Callable[[Any], tuple[float, float, float, float]]) -> list[Any]:
    """Top to bottom; elements side by side (``_beside``) left to right. Items are cut into bands
    of side-by-side elements, each band sorted left to right."""
    bands: list[list[Any]] = []
    for it in sorted(items, key=lambda i: (bbox(i)[1], bbox(i)[0])):
        if bands and any(_beside(bbox(it), bbox(o)) for o in bands[-1]):
            bands[-1].append(it)
        else:
            bands.append([it])
    return [it for band in bands for it in sorted(band, key=lambda i: (bbox(i)[0], bbox(i)[1]))]


# ---------------------------------------------------------------------------------- one page

def _lines(page: Any, exclude: list[tuple[float, float, float, float]]) -> list[_Line]:
    """Every text line outside tables and pictures, with the style most of its letters have."""
    def keep(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char":
            return True
        return not _inside((obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2, exclude)

    out: list[_Line] = []
    for ln in page.filter(keep).extract_text_lines(return_chars=True, strip=True):
        text = _norm(ln["text"])
        chars = [c for c in ln["chars"] if c.get("text", "").strip()]
        if not text or not chars:
            continue
        style = Counter((c["fontname"], round(float(c["size"]), 1),
                         _color_key(c.get("non_stroking_color"))) for c in chars)
        (font, size, color), _ = style.most_common(1)[0]
        white = sum(1 for c in chars if _is_white(c.get("non_stroking_color"))) > len(chars) / 2
        out.append(_Line(text=text, x0=float(ln["x0"]), top=float(ln["top"]), x1=float(ln["x1"]),
                         bottom=float(ln["bottom"]), size=size, font=font, color=color,
                         bold=_is_bold(font), letters=len(chars), white=white))
    return out


def _paragraphs(lines: list[_Line]) -> list[_Para]:
    """Consecutive lines of one font, size and colour, at normal line spacing, one above the
    other: one paragraph. Anything else starts a new one."""
    paras: list[_Para] = []
    for ln in sorted(lines, key=lambda x: (x.top, x.x0)):
        if paras:
            prev = paras[-1].lines[-1]
            gap = ln.top - prev.bottom
            same = (ln.font, ln.size, ln.color) == (prev.font, prev.size, prev.color)
            overlap = min(ln.x1, prev.x1) - max(ln.x0, prev.x0)
            if same and 0 <= gap <= LINE_GAP * ln.size and overlap > 0:
                paras[-1].lines.append(ln)
                continue
        paras.append(_Para([ln]))
    return paras


def _row_bold(page: Any, row_bbox: tuple[float, float, float, float]) -> bool:
    chars = [c for c in page.chars if c.get("text", "").strip()
             and _inside((c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2, [row_bbox], pad=0.0)]
    return bool(chars) and sum(1 for c in chars if _is_bold(c["fontname"])) > len(chars) / 2


def _tables(page: Any) -> list[_Table]:
    """Ruled tables. Cells: ``None`` -> "", inner newlines and runs of spaces -> one space. A row
    whose only text sits in one merged cell is a group row: that text moves to the first cell."""
    out: list[_Table] = []
    for found in page.find_tables():
        raw = found.extract()
        width = max((len(r) for r in raw), default=0)
        cells: list[list[str]] = []
        kept_bboxes: list[tuple[float, float, float, float]] = []
        for r, row_obj in zip(raw, found.rows, strict=False):
            row = [_norm(c) if c else "" for c in r] + [""] * (width - len(r))
            if not any(row):
                continue
            filled = [i for i, c in enumerate(r) if c is not None]
            if len(filled) == 1 and width > 1:                     # one merged cell: a group row
                row = [row[filled[0]]] + [""] * (width - 1)
            cells.append(row)
            kept_bboxes.append(tuple(row_obj.bbox))
        if not cells:
            continue
        table = _Table(bbox=tuple(float(v) for v in found.bbox), cells=cells)  # type: ignore[arg-type]
        if _header_like(cells, [_row_bold(page, b) for b in kept_bboxes]):
            table.header, table.rows = cells[0], cells[1:]
        else:
            table.rows = cells
        out.append(table)
    return out


def _header_like(cells: list[list[str]], bold: list[bool]) -> bool:
    """The first row is a header when every cell has text and it stands out from the body: bold
    over mostly plain rows, or words over a body that holds numbers."""
    if len(cells) < 2 or not all(cells[0]):
        return False
    body_bold = sum(1 for b in bold[1:] if b)
    if bold[0] and body_bold <= (len(bold) - 1) / 2:
        return True
    has_digit = re.compile(r"\d")
    return (not any(has_digit.search(c) for c in cells[0])
            and any(has_digit.search(c) for row in cells[1:] for c in row))


def _figures(page: Any, notes: list[str], number: int) -> list[tuple[float, float, float, float]]:
    x0p, topp, x1p, bottomp = (float(v) for v in page.bbox)
    out: list[tuple[float, float, float, float]] = []
    small = 0
    for im in page.images:
        x0, top = max(float(im["x0"]), x0p), max(float(im["top"]), topp)
        x1, bottom = min(float(im["x1"]), x1p), min(float(im["bottom"]), bottomp)
        if x1 - x0 < MIN_IMAGE_SHARE * page.width or bottom - top < MIN_IMAGE_SHARE * page.height:
            small += 1
            continue
        out.append((x0, top, x1, bottom))
    if small:
        notes.append(f"page {number}: {small} picture(s) under 2% of the page skipped as rules or bullets")
    return out


# ---------------------------------------------------------------------------------- the parser

class OwnParser:
    """Implements ``parsers.Parser``. Nothing to wait for: ``start`` returns "" and ``result``
    parses on the spot."""

    name = NAME

    def start(self, pdf: bytes, doc_id: str, source: Source | None = None) -> str:
        return ""

    def result(self, token: str, pdf: bytes, doc_id: str) -> ParseResult:
        return parse_pdf(pdf, doc_id)


def _open(pdf: bytes) -> Any:
    try:
        import pdfplumber
    except ImportError as exc:                                   # pragma: no cover - extra missing
        raise ParseFailed("own@1 needs pdfplumber (extra ingest)") from exc
    try:
        count = pdfpages.page_count(pdf)
        doc = pdfplumber.open(io.BytesIO(pdf))
    except Exception as exc:  # noqa: BLE001 - any reader error means the file is unreadable
        if "password" in f"{type(exc).__name__} {exc!r}".lower():
            raise ParseFailed("encrypted PDF (a password is needed)") from exc
        raise ParseFailed(f"unreadable PDF ({type(exc).__name__})") from exc
    if getattr(doc.doc, "encryption", None):
        doc.close()
        raise ParseFailed("encrypted PDF")
    if len(doc.pages) != count or count == 0:
        doc.close()
        raise ParseFailed("unreadable PDF (no pages, or the two readers disagree on the page count)")
    return doc


def parse_pdf(pdf: bytes, doc_id: str) -> ParseResult:
    """The whole document: pages, elements in reading order, and the PNG of every picture."""
    started = time.perf_counter()
    notes: list[str] = []
    images: dict[str, bytes] = {}
    doc = _open(pdf)
    works: list[_PageWork] = []
    try:
        for number, page in enumerate(doc.pages, 1):
            try:
                works.append(_read_page(pdf, page, number, images, notes))
            except ParseFailed:
                raise
            except Exception as exc:  # noqa: BLE001 - a page the reader chokes on fails the file
                raise ParseFailed(f"page {number}: unreadable ({type(exc).__name__})") from exc
    finally:
        doc.close()
    _decide_headings(works)
    _decide_continued(works, notes)
    pages = [_to_page(w) for w in works]
    parsed = ParsedDoc(doc_id=doc_id, sha256=sha256(pdf), parser=NAME, pages=pages, cost_usd=0.0,
                       seconds=round(time.perf_counter() - started, 3), notes=notes)
    return ParseResult(doc=parsed, images=images)


def _read_page(pdf: bytes, page: Any, number: int, images: dict[str, bytes],
               notes: list[str]) -> _PageWork:
    width, height = float(page.width), float(page.height)
    work = _PageWork(number=number, width=width, height=height,
                     origin=(float(page.bbox[0]), float(page.bbox[1])), kind="digital")
    kind = pdfpages.page_kind(pdf, number)
    blank = not page.chars and not page.images and not page.curves
    if kind == "scanned" and not blank:
        png = pdfpages.render_page(pdf, number)
        work.kind, work.image = "scanned", sha256(png)
        work.hash = pdfpages.page_hash(pdf, number)
        images[work.image] = png
        notes.append(f"page {number}: scanned (no text layer); left for the describe layer")
        return work
    if blank:
        notes.append(f"page {number}: blank (no text, no pictures)")

    tables = _tables(page)
    figures = _figures(page, notes, number)
    lines = _lines(page, [t.bbox for t in tables] + figures)
    hidden = sum(1 for ln in lines if ln.white or ln.size < TINY_PT)
    if hidden:
        notes.append(f"page {number}: {hidden} line(s) of tiny or white text kept as text "
                     "(for the injection screen)")
    paras = _paragraphs(lines)
    for t in tables:                                     # a "Table ..." line right above: its title
        for p in paras:
            x0, top, x1, bottom = p.bbox
            if (len(p.lines) == 1 and _TABLE_CAPTION.match(p.text)
                    and 0 <= t.bbox[1] - bottom <= CAPTION_GAP_PT
                    and min(x1, t.bbox[2]) - max(x0, t.bbox[0]) > 0):
                t.title = p.text
                paras.remove(p)
                break

    shas: list[str] = []
    png = pdfpages.render_page(pdf, number) if figures else b""
    items: list[_Item] = [_Item("para", p.bbox, para=p) for p in paras]
    items += [_Item("table", t.bbox, table=t) for t in tables]
    for fb in figures:
        crop = pdfpages.crop(png, _box(fb, work))
        sha = sha256(crop)
        images[sha] = crop
        shas.append(sha)
        items.append(_Item("figure", fb, image=sha))
    work.items = reading_order(items, lambda i: i.bbox)
    text = pdfpages.page_text(pdf, number)
    work.hash = sha256((text + "\0" + "\n".join(sorted(shas))).encode("utf-8"))
    return work


def _box(b: tuple[float, float, float, float], work: _PageWork) -> Box:
    ox, oy = work.origin

    def f(v: float, d: float) -> float:
        return round(min(1.0, max(0.0, v / d)), 4)

    return (f(b[0] - ox, work.width), f(b[1] - oy, work.height),
            f(b[2] - ox, work.width), f(b[3] - oy, work.height))


# ---------------------------------------------------------------------------------- whole document

def _furniture(works: list[_PageWork]) -> set[str]:
    """Paragraph texts (digits removed) on more than half of the pages, and on at least two."""
    pages_with: dict[str, set[int]] = {}
    for w in works:
        for it in w.items:
            if it.para is not None:
                pages_with.setdefault(_furniture_key(it.para.text), set()).add(w.number)
    n = len(works)
    return {t for t, ps in pages_with.items() if len(ps) >= 2 and len(ps) > n / 2}


def _body_size(works: list[_PageWork], furniture: set[str]) -> float:
    """The most common size, by letters, of plain text outside tables and page furniture."""
    paras = [it.para for w in works for it in w.items if it.para is not None]
    for pick in (lambda p: not p.first.bold and _furniture_key(p.text) not in furniture,
                 lambda p: _furniture_key(p.text) not in furniture,
                 lambda p: True):
        sizes: Counter[float] = Counter()
        for p in paras:
            if pick(p):
                for ln in p.lines:
                    if ln.size >= TINY_PT:
                        sizes[ln.size] += ln.letters
        if sizes:
            return max(sorted(sizes), key=lambda s: sizes[s])
    return 10.0


def _decide_headings(works: list[_PageWork]) -> None:
    furniture = _furniture(works)
    body = _body_size(works, furniture)
    order = [(w, it) for w in works for it in w.items]
    found: list[tuple[_PageWork, _Item, float]] = []
    for idx, (w, it) in enumerate(order):
        p = it.para
        if p is None:
            continue
        text = p.text
        if (_furniture_key(text) in furniture or len(text) > MAX_HEADING_CHARS
                or len(text.split()) > MAX_HEADING_WORDS or p.first.white):
            continue
        size = p.first.size
        larger = size >= body + LARGER_PT and size >= body * LARGER_SHARE
        if larger and len(p.lines) <= MAX_HEADING_LINES:
            found.append((w, it, size))
            continue
        followed = any(o.para is None or _furniture_key(o.para.text) not in furniture
                       for _, o in order[idx + 1:])
        if (abs(size - body) < LARGER_PT and p.first.bold and len(p.lines) == 1
                and len(text) <= 80 and followed):
            found.append((w, it, size))
    if not found:
        return
    keys = sorted({round(s * 2) / 2 for _, _, s in found}, reverse=True)
    top = [f for f in found if round(f[2] * 2) / 2 == keys[0]]
    title = None
    if (len(keys) > 1 and len(top) == 1 and top[0][0].number == 1 and found[0] is top[0]):
        title = top[0][1]
        keys = keys[1:]
    for _, it, size in found:
        it.heading = 1 if it is title else min(keys.index(round(size * 2) / 2) + 1, 3)


def _flow(w: _PageWork, furniture: set[str]) -> list[_Item]:
    """Tables and text of a page, without its header and footer lines and without pictures."""
    return [it for it in w.items if it.kind == "table"
            or (it.para is not None and _furniture_key(it.para.text) not in furniture)]


def _decide_continued(works: list[_PageWork], notes: list[str]) -> None:
    """A table that opens a page continues the table that ended the page before, when the
    headers agree (or this part repeats none and the column count agrees)."""
    furniture = _furniture(works)
    for prev, cur in zip(works, works[1:], strict=False):
        if prev.kind != "digital" or cur.kind != "digital":
            continue
        before, after = _flow(prev, furniture), _flow(cur, furniture)
        if not before or not after or before[-1].table is None or after[0].table is None:
            continue
        last, first = before[-1].table, after[0].table
        if first.header and first.header == last.header:
            first.continued = True
        elif not first.header and last.header and first.rows and len(first.rows[0]) == len(last.header):
            first.continued, first.header = True, list(last.header)
            notes.append(f"page {cur.number}: a table continued without repeating its header")


def _to_page(w: _PageWork) -> Page:
    elements: list[Element] = []
    for it in w.items:
        box = _box(it.bbox, w)
        if it.para is not None:
            if it.heading is not None:
                elements.append(Element(kind="heading", page=w.number, box=box, text=it.para.text,
                                        level=it.heading))
            else:
                elements.append(Element(kind="text", page=w.number, box=box, text=it.para.text))
        elif it.table is not None:
            t = it.table
            elements.append(Element(kind="table", page=w.number, box=box, text=t.title,
                                    header=list(t.header), rows=[list(r) for r in t.rows],
                                    continued=t.continued))
        else:
            elements.append(Element(kind="figure", page=w.number, box=box, image=it.image))
    return Page(number=w.number, kind=w.kind, width=w.width, height=w.height,  # type: ignore[arg-type]
                hash=w.hash, image=w.image, elements=elements)
