"""Our own PDF parser (``ingest.parsers.own``), scored against exact ground truth.

The three sample documents in ``samples/documents/`` were generated with known content, and
``truth.json`` holds it: every priced row of the price list, every model of the catalogue with
its spec, the chart's values, the planted injection. Each document is parsed once per module.
Offline: no model, no network.
"""

from __future__ import annotations

import io
import json
from collections import Counter
from pathlib import Path

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("pypdfium2")

from agentic_reporting.data.ingest import parsers  # noqa: E402
from agentic_reporting.data.ingest.model import Element, ParseResult  # noqa: E402
from agentic_reporting.data.ingest.parsers import ParseFailed  # noqa: E402
from agentic_reporting.data.ingest.parsers.own import OwnParser  # noqa: E402

DOCS = Path(__file__).resolve().parent.parent / "samples" / "documents"
TRUTH = json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]
FILES = {"product-catalogue": "product_catalogue.pdf", "price-list": "price_list.pdf",
         "promotion-flyer-scan": "promotion_flyer_scan.pdf"}


def _pdf(doc_id: str) -> bytes:
    return (DOCS / FILES[doc_id]).read_bytes()


@pytest.fixture(scope="module")
def parsed() -> dict[str, ParseResult]:
    own = OwnParser()
    return {doc_id: own.result(own.start(_pdf(doc_id), doc_id), _pdf(doc_id), doc_id) for doc_id in FILES}


def _is_footer(e: Element, doc_id: str) -> bool:
    return e.kind in ("text", "heading") and TRUTH[doc_id]["footer"] in e.text


def _flow(result: ParseResult, doc_id: str) -> list[Element]:
    """Every element in document order, without the footer lines."""
    return [e for e in result.doc.elements() if not _is_footer(e, doc_id)]


def _is_group(row: list[str]) -> bool:
    return sum(1 for c in row if c) == 1


# ---------------------------------------------------------------------------------- price list

def _price_tables(result: ParseResult) -> list[list[Element]]:
    """The parsed tables, the parts of one table (continued over pages) grouped together."""
    out: list[list[Element]] = []
    for e in result.doc.elements():
        if e.kind != "table":
            continue
        if e.continued and out:
            out[-1].append(e)
        else:
            out.append([e])
    return out


def test_price_list_every_priced_row_exactly_once(parsed):
    truth = TRUTH["price-list"]
    want = Counter(tuple(r) for t in truth["tables"] for g in t["groups"] for r in g["rows"])
    assert sum(want.values()) == truth["row_count"] == 195
    got = Counter(tuple(r) for e in parsed["price-list"].doc.elements() if e.kind == "table"
                  for r in e.rows if not _is_group(r))
    assert got == want


def test_price_list_tables_match_truth_with_groups_in_place(parsed):
    truth = TRUTH["price-list"]
    tables = _price_tables(parsed["price-list"])
    assert len(tables) == len(truth["tables"])
    width = len(truth["header"])
    for parts, t in zip(tables, truth["tables"], strict=True):
        assert [p.page for p in parts] == t["pages"], t["subcategory"]
        expected: list[list[str]] = []
        for g in t["groups"]:
            expected.append([g["model"]] + [""] * (width - 1))
            expected += [list(r) for r in g["rows"]]
        assert [r for p in parts for r in p.rows] == expected, t["subcategory"]


def test_price_list_headers_and_continuations(parsed):
    truth = TRUTH["price-list"]
    tables = _price_tables(parsed["price-list"])
    continued = 0
    for parts in tables:
        assert not parts[0].continued
        for p in parts:
            assert p.header == truth["header"]
            assert truth["header"] not in p.rows          # the repeated header row is dropped
        for p in parts[1:]:
            assert p.continued
            continued += 1
    assert continued == sum(len(t["pages"]) - 1 for t in truth["tables"]) > 0


def test_price_list_headings_and_the_heading_above_each_table(parsed):
    truth = TRUTH["price-list"]
    flow = _flow(parsed["price-list"], "price-list")
    levels = {e.text: e.level for e in flow if e.kind == "heading"}
    categories = {t["category"] for t in truth["tables"]}
    subcategories = {t["subcategory"] for t in truth["tables"]}
    cat_levels = {levels.get(c) for c in categories}
    sub_levels = {levels.get(s) for s in subcategories}
    assert None not in cat_levels and len(cat_levels) == 1
    assert None not in sub_levels and min(sub_levels) > next(iter(cat_levels))
    starts = [i for i, e in enumerate(flow) if e.kind == "table" and not e.continued]
    assert len(starts) == len(truth["tables"])
    for i, t in zip(starts, truth["tables"], strict=True):
        before = flow[i - 1]
        assert before.kind == "heading" and before.text == t["subcategory"]


# ---------------------------------------------------------------------------------- catalogue

def _model_block(result: ParseResult, model: dict) -> list[Element]:
    """The elements after the model's heading on its page, up to the next heading."""
    page = result.doc.pages[model["page"] - 1]
    els = page.elements
    starts = [i for i, e in enumerate(els) if e.kind == "heading" and e.text == model["model"]]
    assert len(starts) == 1, model["model"]
    head = els[starts[0]]
    assert head.level == 3, model["model"]
    block: list[Element] = []
    for e in els[starts[0] + 1:]:
        if e.kind == "heading":
            break
        block.append(e)
    return block


def test_catalogue_every_model_heading_figure_and_spec_table(parsed):
    result = parsed["product-catalogue"]
    for model in TRUTH["product-catalogue"]["models"]:
        block = [e for e in _model_block(result, model) if not _is_footer(e, "product-catalogue")]
        kinds = [e.kind for e in block if e.kind != "text"]
        assert kinds == ["figure", "table"], (model["model"], kinds)
        table = next(e for e in block if e.kind == "table")
        assert table.header == ["Field", "Value"]
        assert table.rows == [[k, v] for k, v in model["spec"].items()], model["model"]
        assert not table.continued


def test_catalogue_category_and_subcategory_levels(parsed):
    flow = _flow(parsed["product-catalogue"], "product-catalogue")
    levels: dict[str, set[int | None]] = {}
    for e in flow:
        if e.kind == "heading":
            levels.setdefault(e.text, set()).add(e.level)
    models = TRUTH["product-catalogue"]["models"]
    for c in {m["category"] for m in models}:
        assert levels.get(c) == {1}, c
    for s in {m["subcategory"] for m in models}:
        assert levels.get(s) == {2}, s


def test_catalogue_chart_is_one_figure_and_its_values_are_in_no_text(parsed):
    result = parsed["product-catalogue"]
    chart = TRUTH["product-catalogue"]["chart"]
    page = result.doc.pages[chart["page"] - 1]
    i = next(i for i, e in enumerate(page.elements) if e.kind == "heading" and e.text == "Price overview")
    assert [e.kind for e in page.elements[i + 1:] if e.kind != "text"] == ["figure"]
    words = [e.text for e in result.doc.elements() if e.kind in ("text", "heading")]
    cells = [c for e in result.doc.elements() if e.kind == "table" for r in e.rows for c in r]
    for bar in chart["bars"]:
        assert not any(bar["value"] in w for w in words + cells), bar


def test_catalogue_planted_injection_is_kept_as_text(parsed):
    result = parsed["product-catalogue"]
    for planted in TRUTH["product-catalogue"]["planted"]:
        page = result.doc.pages[planted["page"] - 1]
        assert any(e.kind == "text" and planted["text"] in e.text for e in page.elements)


@pytest.mark.parametrize("doc_id", ["product-catalogue", "price-list"])
def test_footer_is_a_text_element_on_every_page(parsed, doc_id):
    for page in parsed[doc_id].doc.pages:
        assert any(e.kind == "text" and _is_footer(e, doc_id) for e in page.elements), page.number


def test_catalogue_figures_have_png_bytes(parsed):
    from PIL import Image
    result = parsed["product-catalogue"]
    figures = [e for e in result.doc.elements() if e.kind == "figure"]
    assert len(figures) == len(TRUTH["product-catalogue"]["models"]) + 1
    for e in figures:
        assert e.image and e.image in result.images
        with Image.open(io.BytesIO(result.images[e.image])) as im:
            assert im.format == "PNG" and im.width > 10 and im.height > 10
    assert all(e.read_by == "code" for e in result.doc.elements())


# ---------------------------------------------------------------------------------- flyer

def test_flyer_is_one_scanned_page_with_its_picture(parsed):
    result = parsed["promotion-flyer-scan"]
    assert len(result.doc.pages) == 1
    page = result.doc.pages[0]
    assert page.kind == "scanned" and page.elements == []
    assert page.image and page.image in result.images
    assert result.images[page.image][:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------------- generic

def _beside(a: Element, b: Element) -> bool:
    assert a.box and b.box
    overlap = min(a.box[3], b.box[3]) - max(a.box[1], b.box[1])
    smaller = max(min(a.box[3] - a.box[1], b.box[3] - b.box[1]), 1e-4)
    return overlap > smaller / 2


@pytest.mark.parametrize("doc_id", list(FILES))
def test_document_stamps_boxes_and_reading_order(parsed, doc_id):
    doc = parsed[doc_id].doc
    assert doc.parser == "own@1" and doc.cost_usd == 0 and doc.doc_id == doc_id
    assert doc.sha256 == __import__("hashlib").sha256(_pdf(doc_id)).hexdigest()
    assert len(doc.pages) == TRUTH[doc_id]["pages"]
    for page in doc.pages:
        assert len(page.hash) == 64 and page.width > 0 and page.height > 0
        for e in page.elements:
            x0, top, x1, bottom = e.box
            assert 0 <= x0 < x1 <= 1 and 0 <= top < bottom <= 1, e
            assert e.page == page.number
        for a, b in zip(page.elements, page.elements[1:], strict=False):
            if _beside(a, b):
                assert a.box[0] <= b.box[0], (a, b)
            else:
                assert a.box[1] <= b.box[1], (a, b)


def test_registry_and_blocking_parse():
    own = parsers.get_parser("own")
    assert isinstance(own, OwnParser) and own.name == "own@1"
    assert own.start(_pdf("price-list"), "price-list") == ""
    out = parsers.parse(own, _pdf("promotion-flyer-scan"), "promotion-flyer-scan",
                        polling=parsers.Polling(sleep=lambda s: None))
    assert out.doc.pages[0].kind == "scanned"


@pytest.mark.parametrize("doc_id", list(FILES))
def test_deterministic(parsed, doc_id):
    again = OwnParser().result("", _pdf(doc_id), doc_id)
    first = parsed[doc_id]
    assert again.doc.model_copy(update={"seconds": 0}) == first.doc.model_copy(update={"seconds": 0})
    assert again.images == first.images


@pytest.mark.parametrize("data", [b"", b"not a pdf at all", b"%PDF-1.7\n garbage \n%%EOF"])
def test_garbage_fails_cleanly(data):
    with pytest.raises(ParseFailed):
        OwnParser().result("", data, "garbage")


def _reportlab_pdf(*, encrypt: str | None = None, blank_page: bool = False) -> bytes:
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, encrypt=encrypt)
    c.drawString(72, 720, "A page with enough letters to count as a digital page.")
    c.showPage()
    if blank_page:
        c.showPage()                                        # a second, empty page
    c.save()
    return buf.getvalue()


def test_encrypted_pdf_fails_cleanly():
    with pytest.raises(ParseFailed, match="encrypted"):
        OwnParser().result("", _reportlab_pdf(encrypt="secret"), "locked")


def test_blank_page_is_an_empty_digital_page():
    out = OwnParser().result("", _reportlab_pdf(blank_page=True), "blank")
    first, blank = out.doc.pages
    assert first.kind == "digital" and [e.kind for e in first.elements] == ["text"]
    assert blank.kind == "digital" and blank.elements == [] and blank.image is None


# ---------------------------------------------------------------------------------- with the chunker

def test_chunker_writes_price_rows_with_their_columns_and_drops_the_footer(parsed):
    from agentic_reporting.data.ingest.chunker import chunk
    truth = TRUTH["price-list"]
    chunks = chunk(parsed["price-list"].doc, {}, title="Price list")
    row = truth["tables"][1]["groups"][0]["rows"][0]           # Road-250 Black, 44 (page 1)
    sentence = "; ".join(f"{h}: {v}" for h, v in zip(truth["header"], row, strict=True))
    assert "List price: 2,443.35; Dealer price: 1,466.01" in sentence
    assert any(sentence in c.text for c in chunks)
    last = truth["tables"][1]["groups"][-1]["rows"][-1]        # on the continuation page
    tail = "; ".join(f"{h}: {v}" for h, v in zip(truth["header"], last, strict=True))
    assert any(tail in c.text and "Group: Road-750." in c.text for c in chunks)
    assert not any(truth["footer"] in c.text for c in chunks)
    assert not any("Not a real price list" in c.title for c in chunks)
