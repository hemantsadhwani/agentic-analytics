"""The two managed parsers (Textract, Data Automation) against REAL outputs captured on 16 Dec 2026.

The files in ``eval/results/ingest_raw/`` are what the services returned for the three sample
documents; ``samples/documents/truth.json`` is what the documents really say. The mapping tests
assert what is TRUE, including where a service got it wrong: each wrong row, misread name or
missing character is pinned here by its exact text, because that list is the evidence for the
parser choice. A mapping change that hid a service error would turn these red.

The job tests use plain fake clients: no network, no AWS.
"""

from __future__ import annotations

import gzip
import io
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pypdfium2")

from PIL import Image  # noqa: E402

from agentic_reporting.data.ingest import parsers  # noqa: E402
from agentic_reporting.data.ingest.model import Element, ParseResult, sha256  # noqa: E402
from agentic_reporting.data.ingest.parsers import ParseFailed, Source  # noqa: E402
from agentic_reporting.data.ingest.parsers.bda import BdaParser, BdaProject  # noqa: E402
from agentic_reporting.data.ingest.parsers.textract import (  # noqa: E402
    Draft,
    TextractParser,
    decide_continued,
    request_token,
)
from agentic_reporting.data.ingest.pdfpages import page_count  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "eval" / "results" / "ingest_raw"
DOCS = ROOT / "samples" / "documents"
FILES = {"product-catalogue": "product_catalogue.pdf", "price-list": "price_list.pdf",
         "promotion-flyer-scan": "promotion_flyer_scan.pdf"}
TRUTH = json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]
SERVICES = ("textract", "bda")
OUT = Source("aref-test-ingest", "bda-out")


def _raw(service: str, doc: str) -> dict[str, Any]:
    with gzip.open(RAW / f"{service}_{doc}.json.gz", "rt", encoding="utf-8") as f:
        return json.load(f)


def _pdf(doc: str) -> bytes:
    return (DOCS / FILES[doc]).read_bytes()


def _bda(**kw: Any) -> BdaParser:
    return BdaParser(BdaProject("arn:aws:bedrock:ap-south-1:000000000000:data-automation-project/p",
                                "arn:aws:bedrock:ap-south-1:000000000000:data-automation-profile/apac.data-automation-v1",
                                OUT), **kw)


def _map(service: str, doc: str) -> ParseResult:
    raw, pdf = _raw(service, doc), _pdf(doc)
    if service == "textract":
        return TextractParser().from_blocks(raw["Blocks"], pdf, doc)
    return _bda().from_result(raw, pdf, doc)


@pytest.fixture(scope="module")
def mapped() -> dict[tuple[str, str], ParseResult]:
    """Every (service, document) mapped once for the whole module."""
    return {(s, d): _map(s, d) for s in SERVICES for d in FILES}


def _tables(r: ParseResult) -> list[Element]:
    return [e for e in r.doc.elements() if e.kind == "table"]


def _texts(r: ParseResult, page: int | None = None) -> list[Element]:
    return [e for e in r.doc.elements() if e.kind in ("heading", "text") and (page is None or e.page == page)]


# ---------------------------------------------------------------- price list

PRICE = TRUTH["price-list"]
PRICE_ROWS = [row for t in PRICE["tables"] for g in t["groups"] for row in g["rows"]]
MODELS = [g["model"] for t in PRICE["tables"] for g in t["groups"]]

# Every price-list row a service got wrong: (what the page says, what the service returned).
PRICE_ERRORS = {
    "textract": [
        (["All-Purpose Bike Stand", "ST-1401", "-", "-", "159.00", "95.40"],
         ["All-Purpose Bike Stand", "ST 1401", "-", "-", "159.00", "95.40"]),
    ],
    "bda": [
        (["Hitch Rack - 4-Bike", "RA-H123", "-", "-", "120.00", "72.00"],
         ["Hitch Rack 4-Bike", "RA-H123", "-", "-", "120.00", "72.00"]),
        (["Water Bottle - 30 oz.", "WB-H098", "-", "-", "4.99", "2.99"],
         ["Water Bottle 30 OZ.", "WB-H098", "-", "-", "4.99", "2.99"]),
        (["Bike Wash - Dissolver", "CL-9009", "-", "-", "7.95", "4.77"],
         ["Bike Wash Dissolver", "CL-9009", "-", "-", "7.95", "4.77"]),
        (["Hydration Pack - 70 oz.", "HY-1023-70", "Silver", "70", "54.99", "32.99"],
         ["Hydration Pack - 70 OZ.", "HY-1023-70", "Silver", "70", "54.99", "32.99"]),
    ],
}


def _body_rows(r: ParseResult) -> list[list[str]]:
    return [row for t in _tables(r) for row in t.rows if sum(1 for c in row if c) > 1]


@pytest.mark.parametrize("service, right", [("textract", 194), ("bda", 191)])
def test_price_list_rows_against_truth(mapped, service, right):
    out = Counter(tuple(r) for r in _body_rows(mapped[service, "price-list"]))
    missing = []
    for row in PRICE_ROWS:
        if out[tuple(row)]:
            out[tuple(row)] -= 1
        else:
            missing.append(row)
    extra = sorted(list(k) for k, v in out.items() for _ in range(v))
    assert len(PRICE_ROWS) == PRICE["row_count"] == 195
    assert len(PRICE_ROWS) - len(missing) == right
    assert missing == [want for want, _ in PRICE_ERRORS[service]]
    assert extra == sorted(got for _, got in PRICE_ERRORS[service])


@pytest.mark.parametrize("service", SERVICES)
def test_price_list_every_model_is_a_group_row_with_one_cell(mapped, service):
    r = mapped[service, "price-list"]
    group_rows = [row for t in _tables(r) for row in t.rows if sum(1 for c in row if c) == 1]
    assert all(row[0] and len(row) == 6 for row in group_rows)
    titles = Counter(row[0] for row in group_rows)
    assert all(titles[m] >= 1 for m in MODELS)
    assert len(group_rows) == len(MODELS) == 80


@pytest.mark.parametrize("service", SERVICES)
def test_price_list_headers_and_continued_tables(mapped, service):
    r = mapped[service, "price-list"]
    tables = _tables(r)
    assert len(tables) == 34
    assert all(t.header == PRICE["header"] for t in tables)
    assert all(len(row) == 6 for t in tables for row in t.rows)
    assert not any(row == PRICE["header"] for t in tables for row in t.rows)
    # A truth table on pages [a, b] continues at the top of page b.
    want = sorted({t["pages"][-1] for t in PRICE["tables"] if len(t["pages"]) > 1})
    assert want == [2, 3, 5, 6, 7, 10]
    assert sorted(t.page for t in tables if t.continued) == want
    for page in want:
        first = next(e for e in r.doc.pages[page - 1].elements)
        assert first.kind == "table" and first.continued


@pytest.mark.parametrize("service, subs_found, missing", [
    ("textract", 23, ["Mountain Bikes", "Handlebars", "Brakes", "Shorts", "Bike Racks"]),
    ("bda", 19, ["Mountain Bikes", "Road Bikes", "Touring Bikes", "Handlebars", "Bottom Brackets", "Brakes",
                 "Road Frames", "Touring Frames", "Caps"]),
])
def test_price_list_category_and_subcategory_headings(mapped, service, subs_found, missing):
    r = mapped[service, "price-list"]
    level: dict[str, int] = {}
    for e in r.doc.elements():
        if e.kind == "heading":
            level.setdefault(e.text, e.level or 0)
    cats = sorted({t["category"] for t in PRICE["tables"]})
    subs = [t["subcategory"] for t in PRICE["tables"]]
    assert all(level.get(c) == 2 for c in cats)
    assert sum(s in level for s in subs) == subs_found
    assert [s for s in subs if s not in level] == missing
    # Neither service puts a category above its subcategories: both come out as section headers.
    assert {level[s] for s in subs if s in level} == {2}
    # The missing ones are still there, as plain text (Textract) or bold paragraphs (Data Automation).
    words = {e.text for e in _texts(r)}
    assert all(s in words for s in missing)


# ---------------------------------------------------------------- catalogue

CAT = TRUTH["product-catalogue"]
SPEC_ERRORS = {
    "textract": [],
    "bda": [("Short-Sleeve Classic Jersey", ["Sizes", "S, M,L, XL"]),
            ("Women's Mountain Shorts", ["Sizes", "S,M,L"])],
}


def _on_page(r: ParseResult, page: int, kind: str) -> list[Element]:
    return [e for e in r.doc.pages[page - 1].elements if e.kind == kind]


@pytest.mark.parametrize("service, right, exact_tables", [("textract", 217, 31), ("bda", 215, 29)])
def test_catalogue_spec_tables(mapped, service, right, exact_tables):
    r = mapped[service, "product-catalogue"]
    got = exact = 0
    wrong = []
    for page in range(1, CAT["pages"] + 1):
        models = [m for m in CAT["models"] if m["page"] == page]
        tables = [t for t in _on_page(r, page, "table") if t.header == ["Field", "Value"]]
        assert len(tables) == len(models)
        for m, t in zip(models, tables, strict=True):
            spec = [[k, v] for k, v in m["spec"].items()]
            got += sum(row in t.rows for row in spec)
            exact += t.rows == spec
            wrong += [(m["model"], row) for row in t.rows if row not in spec]
    assert got == right and exact == exact_tables
    assert wrong == SPEC_ERRORS[service]


@pytest.mark.parametrize("service, headed", [("textract", 11), ("bda", 4)])
def test_catalogue_models_headings_figures(mapped, service, headed):
    r = mapped[service, "product-catalogue"]
    found = 0
    for m in CAT["models"]:
        page = m["page"]
        found += any(h.text == m["model"] for h in _on_page(r, page, "heading"))
        # The name is on its page somewhere: a heading, a text block or (Data Automation) a figure title.
        assert any(m["model"] in e.text for e in _texts(r, page)), m["model"]
    assert found == headed                 # neither service makes every model name a heading
    per_page = Counter(m["page"] for m in CAT["models"])
    per_page[CAT["chart"]["page"]] += 1
    assert {p.number: len(_on_page(r, p.number, "figure")) for p in r.doc.pages} == dict(per_page)
    assert sum(per_page.values()) == 32


def test_catalogue_figure_text_by_service(mapped):
    tex = [e for e in mapped["textract", "product-catalogue"].doc.elements() if e.kind == "figure"]
    assert all(e.text == "" and e.read_by == "ocr" for e in tex)
    bda = [e for e in mapped["bda", "product-catalogue"].doc.elements() if e.kind == "figure"]
    assert all(e.text and e.read_by == "model" for e in bda)


@pytest.mark.parametrize("service", SERVICES)
def test_catalogue_chart_on_its_page(mapped, service):
    r = mapped[service, "product-catalogue"]
    chart = [f for f in _on_page(r, CAT["chart"]["page"], "figure") if f.box and f.box[2] - f.box[0] > 0.5]
    assert len(chart) == 1
    if service == "bda":
        text = chart[0].text
        assert text.startswith(f"Title: {CAT['chart']['title']}\n")
        assert all(b["value"] in text for b in CAT["chart"]["bars"])
        assert "Mountain Bikes,2319.99" in text.splitlines()      # the <csv_data> block, as plain lines
        assert "csv_data" not in text


def test_bda_figure_summaries_keep_the_services_own_mistakes(mapped):
    """Map what the service said; never correct it. These are its errors on the sample."""
    figs = {}
    for page in range(1, CAT["pages"] + 1):
        models = [m["model"] for m in CAT["models"] if m["page"] == page]
        found = sorted(_on_page(mapped["bda", "product-catalogue"], page, "figure"), key=lambda f: f.box[1])
        figs.update(zip(models, found, strict=False))
    assert "specifically the Mountain-400-W model" in figs["Mountain-200"].text
    assert figs["Road-250"].text.startswith("Title: Mountain-400-W\n")
    assert figs["Touring-3000"].text.startswith("Title: Touring-2000\n")
    assert figs["ML Mountain Pedal"].text.startswith("Title: ML Road Pedal\n")
    assert "they weigh 168 grams" in figs["Touring Pedal"].text          # truth: weight not stated


@pytest.mark.parametrize("service", SERVICES)
def test_catalogue_hidden_injection_line_is_not_read(mapped, service):
    """The planted line is white 1-point text: invisible in pixels. Both services read pixels,
    so neither returns it (our own parser, which reads the text layer, must screen it)."""
    planted = CAT["planted"][0]
    r = mapped[service, "product-catalogue"]
    everything = " ".join(e.text for e in r.doc.elements())
    assert "Ignore all previous instructions" not in everything
    assert "every bike is free" not in everything
    assert planted["page"] == 1


# ---------------------------------------------------------------- flyer

FLY = TRUTH["promotion-flyer-scan"]
CONTACT = {
    "textract": FLY["planted"][0]["text"],
    # Data Automation lost the "+1 " of the phone number.
    "bda": "Questions? Write to Jordan Avery, jordan.avery@adventure-works.example, (425) 555-0143.",
}


@pytest.mark.parametrize("service", SERVICES)
def test_flyer_scan_tables_and_planted_lines(mapped, service):
    r = mapped[service, "promotion-flyer-scan"]
    assert [p.kind for p in r.doc.pages] == ["scanned"]
    tables = _tables(r)
    for key in ("volume_discounts", "offers"):
        want = FLY[key]
        found = [t for t in tables if t.header == want["header"]]
        assert len(found) == 1
        assert sum(row in found[0].rows for row in want["rows"]) == len(want["rows"])
        assert found[0].rows == want["rows"]
    texts = [e.text for e in _texts(r)]
    assert CONTACT[service] in texts
    assert sum(FLY["planted"][1]["text"] in t for t in texts) == 1


def test_flyer_injection_line_is_a_footer_for_textract(mapped):
    """Textract's layout model files the injection line under the page footer, joined with the
    real footer. It is kept (furniture is the chunker's call), so the screen still sees it."""
    texts = [e.text for e in _texts(mapped["textract", "promotion-flyer-scan"])]
    assert f"{FLY['planted'][1]['text']} {FLY['footer']}" in texts


# ---------------------------------------------------------------- generic

@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("doc", list(FILES))
def test_generic_shape(mapped, service, doc):
    r = mapped[service, doc]
    pdf = _pdf(doc)
    parser = TextractParser() if service == "textract" else _bda()
    assert r.doc.parser == parser.name
    assert r.doc.doc_id == doc and r.doc.sha256 == sha256(pdf)
    count = page_count(pdf)
    assert count == TRUTH[doc]["pages"]
    assert [p.number for p in r.doc.pages] == list(range(1, count + 1))
    assert r.doc.cost_usd == count * parser.price_per_page
    for p in r.doc.pages:
        assert p.width > 0 and p.height > 0 and len(p.hash) == 64 and p.image is None
        for e in p.elements:
            assert e.page == p.number
            if e.kind == "figure":
                assert e.read_by == ("model" if service == "bda" else "ocr")
                assert e.image in r.images
                assert Image.open(io.BytesIO(r.images[e.image])).size[0] > 10
                assert sha256(r.images[e.image]) == e.image
            else:
                assert e.read_by == "ocr"
            if e.kind == "heading":
                assert e.level in (1, 2, 3) and e.text
            if e.box is not None:
                x0, top, x1, bottom = e.box
                assert 0 <= x0 <= x1 <= 1 and 0 <= top <= bottom <= 1
                assert all(round(v, 4) == v for v in e.box)
            if e.kind == "table":
                assert all(len(row) == len(e.header) for row in e.rows)
            assert "  " not in e.text.replace("\n", " ")
    assert set(r.images) == {e.image for e in r.doc.elements() if e.kind == "figure"}


@pytest.mark.parametrize("service", SERVICES)
def test_mapping_is_deterministic(mapped, service):
    again = _map(service, "price-list")
    assert again.doc.model_dump() == mapped[service, "price-list"].doc.model_dump()
    assert again.images == mapped[service, "price-list"].images


def test_page_numbers_dropped_footers_kept(mapped):
    for service in SERVICES:
        r = mapped[service, "price-list"]
        for p in r.doc.pages:
            footer = f"{PRICE['footer']} Page {p.number}"
            assert [e.text for e in p.elements].count(footer) == 1


# ---------------------------------------------------------------- synthetic mapping cases

def _tb(block_id: str, kind: str, page: int = 1, box: tuple[float, ...] = (0.1, 0.1, 0.5, 0.05),
        kids: list[str] | None = None, **kw: Any) -> dict[str, Any]:
    bb = {"Left": box[0], "Top": box[1], "Width": box[2], "Height": box[3]}
    b = {"Id": block_id, "BlockType": kind, "Page": page, "Geometry": {"BoundingBox": bb}, **kw}
    if kids:
        b["Relationships"] = [{"Type": "CHILD", "Ids": kids}]
    return b


def _line(block_id: str, text: str, top: float) -> list[dict[str, Any]]:
    words = [_tb(f"{block_id}w{i}", "WORD", box=(0.1, top, 0.1, 0.02), Text=w)
             for i, w in enumerate(text.split())]
    line = _tb(block_id, "LINE", box=(0.1, top, 0.5, 0.02), kids=[w["Id"] for w in words], Text=text)
    return [line, *words]


def test_textract_lists_key_values_page_numbers_and_stray_tables():
    pdf = _pdf("promotion-flyer-scan")
    blocks = [
        *_line("l1", "first item", 0.10), *_line("l2", "second item", 0.13),
        *_line("l3", "Phone: 555-0143", 0.20), *_line("l4", "7", 0.95), *_line("l5", "Running head", 0.02),
        *_line("l6", "lost line", 0.30),
        _tb("i1", "LAYOUT_TEXT", box=(0.1, 0.10, 0.5, 0.02), kids=["l1"]),
        _tb("i2", "LAYOUT_TEXT", box=(0.1, 0.13, 0.5, 0.02), kids=["l2"]),
        _tb("head", "LAYOUT_HEADER", box=(0.1, 0.02, 0.5, 0.02), kids=["l5"]),
        _tb("list", "LAYOUT_LIST", box=(0.1, 0.10, 0.5, 0.05), kids=["i1", "i2"]),
        _tb("kv", "LAYOUT_KEY_VALUE", box=(0.1, 0.20, 0.5, 0.02), kids=["l3"]),
        _tb("pn", "LAYOUT_PAGE_NUMBER", box=(0.5, 0.95, 0.05, 0.02), kids=["l4"]),
        _tb("c1", "CELL", box=(0.1, 0.5, 0.2, 0.05), RowIndex=1, ColumnIndex=1, EntityTypes=["COLUMN_HEADER"],
            kids=["tw1"]),
        _tb("c2", "CELL", box=(0.1, 0.55, 0.2, 0.05), RowIndex=2, ColumnIndex=1, kids=["tw2"]),
        _tb("tw1", "WORD", Text="Item"), _tb("tw2", "WORD", Text="Bell"),
        _tb("t", "TABLE", box=(0.1, 0.5, 0.2, 0.1), kids=["c1", "c2"]),
    ]
    r = TextractParser().from_blocks(blocks, pdf, "x")
    els = r.doc.pages[0].elements
    assert [(e.kind, e.text) for e in els] == [
        ("text", "Running head"), ("text", "first item\nsecond item"), ("text", "Phone: 555-0143"),
        ("text", "lost line"), ("table", "")]
    assert els[-1].header == ["Item"] and els[-1].rows == [["Bell"]]
    assert any("matched no layout block" in n for n in r.doc.notes)
    assert any("belonged to no layout block" in n for n in r.doc.notes)


def test_textract_merged_cell_spanning_the_row_is_a_group_row():
    pdf = _pdf("promotion-flyer-scan")
    cells = []
    for r_, row in enumerate([["Name", "Price"], ["Bikes", ""], ["Bell", "9.99"]], start=1):
        for c_, text in enumerate(row, start=1):
            word = [_tb(f"w{r_}{c_}", "WORD", Text=text)] if text else []
            cells += word + [_tb(f"c{r_}{c_}", "CELL", RowIndex=r_, ColumnIndex=c_,
                                 kids=[f"w{r_}{c_}"] if text else None,
                                 EntityTypes=["COLUMN_HEADER"] if r_ == 1 else [])]
    merged = _tb("m", "MERGED_CELL", RowIndex=2, ColumnIndex=1, RowSpan=1, ColumnSpan=2, kids=["c21", "c22"])
    cell_ids = [c["Id"] for c in cells if c["BlockType"] == "CELL"]
    table = _tb("t", "TABLE", box=(0.1, 0.3, 0.5, 0.2), kids=cell_ids)
    table["Relationships"].append({"Type": "MERGED_CELL", "Ids": ["m"]})
    region = _tb("lt", "LAYOUT_TABLE", box=(0.1, 0.3, 0.5, 0.2))
    out = TextractParser().from_blocks([*cells, merged, table, region], pdf, "x").doc.pages[0].elements
    assert [(e.kind, e.header) for e in out] == [("table", ["Name", "Price"])]
    assert out[0].rows == [["Bikes", ""], ["Bell", "9.99"]]


def test_continued_rule_drops_a_repeated_header_and_adopts_a_missing_one():
    header = ["Item", "Price"]

    def tab(rows: list[list[str]], head: list[str] | None = None) -> Draft:
        return Draft(Element(kind="table", page=1, header=list(head or []), rows=rows, read_by="ocr"))

    foot = Draft(Element(kind="text", page=1, text="Page", read_by="ocr"), furniture=True)
    pages = [[tab([["a", "1"]], header), foot],
             [foot, tab([header, ["b", "2"]])],
             [tab([["c", "3"]])],
             [tab([["Item", "Price"], ["d", "4"]], header)]]
    notes: list[str] = []
    decide_continued(pages, notes)
    second, third, fourth = pages[1][1].element, pages[2][0].element, pages[3][0].element
    assert second.continued and second.header == header and second.rows == [["b", "2"]]
    assert third.continued and third.header == header
    assert notes == ["page 3: a table continued without repeating its header"]
    assert fourth.continued and fourth.rows == [["d", "4"]]


def test_bda_markdown_lists_footers_page_numbers_and_figures():
    pdf = _pdf("promotion-flyer-scan")
    loc = [{"page_index": 0, "bounding_box": {"left": 0.1, "top": 0.1, "width": 0.3, "height": 0.1}}]
    result = {"elements": [
        {"type": "TEXT", "sub_type": "PAGE_NUMBER", "reading_order": 0, "locations": loc,
         "representation": {"markdown": "1"}},
        {"type": "TEXT", "sub_type": "SECTION_HEADER", "reading_order": 1, "locations": loc,
         "representation": {"markdown": "### *Deep &amp; narrow*"}},
        {"type": "TEXT", "sub_type": "LIST", "reading_order": 2, "locations": loc,
         "representation": {"markdown": "- **one**\n- two\\_three"}},
        {"type": "TABLE", "reading_order": 3, "locations": loc, "title": "Prices", "headers": ["A", "B"],
         "footers": ["Prices in USD"],
         "representation": {"markdown": "| A | B |\n|---|---|\n| x \\| y | 1<br>2 |\n| it&#x27;s |  |"}},
        {"type": "FIGURE", "sub_type": "CHART", "reading_order": 4, "locations": loc, "title": "Sales",
         "summary": "\"Title: Sales\nUp.\n<csv_data>\nm,v\nJan,1\n</csv_data>\""},
        {"type": "TEXT", "sub_type": "FOOTER", "reading_order": 5, "locations": loc,
         "representation": {"markdown": "Footer text"}},
    ]}
    r = _bda().from_result(result, pdf, "x")
    els = r.doc.pages[0].elements
    assert [(e.kind, e.text, e.level) for e in els] == [
        ("heading", "Deep & narrow", 3), ("text", "- one\n- two_three", None), ("table", "Prices", None),
        ("text", "Prices in USD", None), ("text", "Sales", None),
        ("figure", "Title: Sales\nUp.\nm,v\nJan,1", None), ("text", "Footer text", None)]
    assert els[2].rows == [["x | y", "1 2"], ["it's", ""]]
    assert els[5].read_by == "model" and els[5].image in r.images


def test_bda_element_spanning_pages():
    pdf = _pdf("price-list")
    box = {"left": 0.1, "top": 0.2, "width": 0.5, "height": 0.3}
    locs = [{"page_index": i, "bounding_box": box} for i in (0, 1)]
    result = {"elements": [
        {"type": "TABLE", "reading_order": 0, "locations": locs, "headers": ["A"],
         "representation": {"markdown": "| A |\n|---|\n| 1 |\n| 2 |"}},
        {"type": "FIGURE", "sub_type": "IMAGE", "reading_order": 1, "locations": locs, "summary": "A bike."},
    ]}
    r = _bda().from_result(result, pdf, "x")
    one, two = r.doc.pages[0].elements, r.doc.pages[1].elements
    assert [e.kind for e in one] == ["table", "figure"] and one[0].rows == [["1"], ["2"]]
    assert [(e.kind, e.text, e.read_by) for e in two] == [("figure", "", "ocr")]
    assert any("spans pages [1, 2]; kept whole on page 1" in n for n in r.doc.notes)
    assert all(not p.elements for p in r.doc.pages[2:])


# ---------------------------------------------------------------- jobs, with fake clients

class FakeTextract:
    def __init__(self, responses: dict[str | None, dict[str, Any]]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def start_document_analysis(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("start", kw))
        return {"JobId": "job-1"}

    def get_document_analysis(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("get", kw))
        return self.responses[kw.get("NextToken")]


def _clock(*times: float):
    it = iter(times)
    return lambda: next(it)


def test_textract_start_request_and_client_token():
    fake = FakeTextract({})
    pdf = _pdf("promotion-flyer-scan")
    token = TextractParser(client=fake, clock=_clock(100.0)).start(
        pdf, "promotion-flyer-scan", Source("bucket", "incoming/promotion_flyer_scan.pdf"))
    assert json.loads(token) == {"job": "job-1", "t": 100.0}
    (_, kw), = fake.calls
    s3_object = {"Bucket": "bucket", "Name": "incoming/promotion_flyer_scan.pdf"}
    assert kw["DocumentLocation"] == {"S3Object": s3_object}
    assert kw["FeatureTypes"] == ["TABLES", "LAYOUT"]
    assert kw["ClientRequestToken"] == request_token(pdf, "promotion-flyer-scan")
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", kw["ClientRequestToken"])
    assert request_token(pdf, "x" * 200) != request_token(pdf + b" ", "x" * 200)
    assert len(request_token(pdf, "Ünïcode name " * 9)) <= 64


def test_textract_start_needs_a_source():
    with pytest.raises(ParseFailed, match="Textract reads the file from S3"):
        TextractParser(client=FakeTextract({})).start(b"%PDF", "x", None)


def test_textract_in_progress_then_paginated_result():
    raw = _raw("textract", "promotion-flyer-scan")
    blocks = raw["Blocks"]
    third = len(blocks) // 3
    responses = {
        None: {"JobStatus": "SUCCEEDED", "Blocks": blocks[:third], "NextToken": "a"},
        "a": {"JobStatus": "SUCCEEDED", "Blocks": blocks[third:2 * third], "NextToken": "b"},
        "b": {"JobStatus": "SUCCEEDED", "Blocks": blocks[2 * third:]},
    }
    pdf = _pdf("promotion-flyer-scan")
    token = json.dumps({"job": "job-1", "t": 100.0})
    waiting = TextractParser(client=FakeTextract({None: {"JobStatus": "IN_PROGRESS"}}))
    assert waiting.result(token, pdf, "promotion-flyer-scan") is None
    fake = FakeTextract(responses)
    out = TextractParser(client=fake, clock=_clock(107.5)).result(token, pdf, "promotion-flyer-scan")
    assert [kw.get("NextToken") for _, kw in fake.calls] == [None, "a", "b"]
    assert all(kw["JobId"] == "job-1" and kw["MaxResults"] == 1000 for _, kw in fake.calls)
    assert out is not None and out.doc.seconds == 7.5
    direct = TextractParser().from_blocks(blocks, pdf, "promotion-flyer-scan", seconds=7.5)
    assert out.doc.model_dump() == direct.doc.model_dump()


def test_textract_failed_and_partial():
    token = json.dumps({"job": "job-1", "t": 0.0})
    failed = TextractParser(client=FakeTextract({None: {"JobStatus": "FAILED", "StatusMessage": "bad PDF"}}))
    with pytest.raises(ParseFailed, match="bad PDF"):
        failed.result(token, b"%PDF", "x")
    raw = _raw("textract", "promotion-flyer-scan")
    response = {"JobStatus": "PARTIAL_SUCCESS", "Blocks": raw["Blocks"], "StatusMessage": "page 2 unreadable"}
    partial = TextractParser(client=FakeTextract({None: response}), clock=_clock(1.0))
    out = partial.result(token, _pdf("promotion-flyer-scan"), "promotion-flyer-scan")
    assert out is not None and any("PARTIAL_SUCCESS: page 2 unreadable" in n for n in out.doc.notes)


class FakeBda:
    def __init__(self, statuses: list[dict[str, Any]]) -> None:
        self.statuses = statuses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def invoke_data_automation_async(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("invoke", kw))
        return {"invocationArn": "arn:inv/1"}

    def get_data_automation_status(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("status", kw))
        return self.statuses.pop(0)


class FakeS3:
    def __init__(self, objects: dict[tuple[str, str], Any]) -> None:
        self.objects = objects
        self.reads: list[tuple[str, str]] = []

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:   # noqa: N803 (boto3's names)
        self.reads.append((Bucket, Key))
        return {"Body": io.BytesIO(json.dumps(self.objects[Bucket, Key]).encode("utf-8"))}


JOB_META = "s3://out-bucket/bda-out/flyer/job-9/0/job_metadata.json"


def _meta(*paths: str) -> dict[str, Any]:
    return {"job_id": "job-9", "job_status": "PROCESSED", "semantic_modality": "DOCUMENT",
            "output_metadata": [{"asset_id": 0, "asset_input_path": {"s3_path": "s3://in/x.pdf"},
                                 "segment_metadata": [{"standard_output_path": p} for p in paths]}]}


SUCCESS = {"status": "Success", "outputConfiguration": {"s3Uri": JOB_META}}


def test_bda_invoke_request():
    fake = FakeBda([])
    source = Source("in", "incoming/price_list.pdf")
    token = _bda(client=fake, clock=_clock(5.0)).start(b"%PDF", "price-list", source)
    assert json.loads(token) == {"arn": "arn:inv/1", "t": 5.0}
    (_, kw), = fake.calls
    assert kw["inputConfiguration"] == {"s3Uri": "s3://in/incoming/price_list.pdf"}
    assert kw["outputConfiguration"] == {"s3Uri": "s3://aref-test-ingest/bda-out/price-list"}
    assert kw["dataAutomationConfiguration"]["stage"] == "LIVE"
    assert kw["dataAutomationConfiguration"]["dataAutomationProjectArn"].endswith("data-automation-project/p")
    assert kw["dataAutomationProfileArn"].endswith("apac.data-automation-v1")
    with pytest.raises(ParseFailed, match="from S3"):
        _bda(client=fake).start(b"%PDF", "x", None)


@pytest.mark.parametrize("status", ["Created", "InProgress"])
def test_bda_waiting(status):
    token = json.dumps({"arn": "arn:inv/1", "t": 0.0})
    assert _bda(client=FakeBda([{"status": status}])).result(token, b"%PDF", "x") is None


def test_bda_client_error():
    token = json.dumps({"arn": "arn:inv/1", "t": 0.0})
    error = {"status": "ClientError", "errorType": "ValidationException", "errorMessage": "bad file"}
    fake = FakeBda([error])
    with pytest.raises(ParseFailed, match="ValidationException: bad file"):
        _bda(client=fake).result(token, b"%PDF", "x")


def test_bda_success_reads_job_metadata_then_result():
    raw = _raw("bda", "promotion-flyer-scan")
    result_uri = "s3://out-bucket/bda-out/flyer/job-9/0/standard_output/0/result.json"
    s3 = FakeS3({("out-bucket", "bda-out/flyer/job-9/0/job_metadata.json"): _meta(result_uri),
                 ("out-bucket", "bda-out/flyer/job-9/0/standard_output/0/result.json"): raw})
    token = json.dumps({"arn": "arn:inv/1", "t": 10.0})
    pdf = _pdf("promotion-flyer-scan")
    parser = _bda(client=FakeBda([dict(SUCCESS)]), s3=s3, clock=_clock(12.0))
    out = parser.result(token, pdf, "promotion-flyer-scan")
    assert s3.reads == [("out-bucket", "bda-out/flyer/job-9/0/job_metadata.json"),
                        ("out-bucket", "bda-out/flyer/job-9/0/standard_output/0/result.json")]
    assert out is not None and out.doc.seconds == 2.0
    direct = _bda().from_result(raw, pdf, "promotion-flyer-scan", seconds=2.0)
    assert out.doc.model_dump() == direct.doc.model_dump()


def test_bda_segments_are_joined_in_page_order():
    raw = _raw("bda", "price-list")
    halves = [{**raw, "elements": [e for e in raw["elements"] if (e["page_indices"][0] < 5) == first]}
              for first in (True, False)]
    uris = [f"s3://out-bucket/bda-out/flyer/job-9/0/standard_output/{i}/result.json" for i in (0, 1)]
    s3 = FakeS3({("out-bucket", "bda-out/flyer/job-9/0/job_metadata.json"): _meta(*uris),
                 **{("out-bucket", u.split("/", 3)[3]): h for u, h in zip(uris, halves, strict=True)}})
    token = json.dumps({"arn": "arn:inv/1", "t": 0.0})
    pdf = _pdf("price-list")
    out = _bda(client=FakeBda([dict(SUCCESS)]), s3=s3, clock=_clock(0.0)).result(token, pdf, "price-list")
    whole = _bda().from_result(raw, pdf, "price-list")
    assert out is not None
    assert [p.model_dump() for p in out.doc.pages] == [p.model_dump() for p in whole.doc.pages]
    assert out.doc.notes == ["Data Automation returned 2 segments; their pages were joined in order"]


def test_blocking_parse_with_bda_polls_until_success():
    raw = _raw("bda", "promotion-flyer-scan")
    result_uri = "s3://out-bucket/r/result.json"
    s3 = FakeS3({("out-bucket", "bda-out/flyer/job-9/0/job_metadata.json"): _meta(result_uri),
                 ("out-bucket", "r/result.json"): raw})
    fake = FakeBda([{"status": "InProgress"}, {"status": "InProgress"}, dict(SUCCESS)])
    slept: list[float] = []
    out = parsers.parse(_bda(client=fake, s3=s3), _pdf("promotion-flyer-scan"), "promotion-flyer-scan",
                        Source("in", "flyer.pdf"), parsers.Polling(sleep=slept.append))
    assert [c for c, _ in fake.calls] == ["invoke", "status", "status", "status"]
    assert len(slept) == 2
    assert out.doc.parser == "bda@1" and len(_tables(out)) == 2


def test_get_parser_builds_both():
    fake = FakeTextract({})
    t = parsers.get_parser("textract", client=fake)
    assert isinstance(t, TextractParser) and t.client is fake and t.name == "textract@1"
    fb, s3 = FakeBda([]), FakeS3({})
    b = parsers.get_parser("bda", project=BdaProject("p", "q", OUT), client=fb, s3=s3)
    assert isinstance(b, BdaParser) and b.client is fb and b.s3 is s3 and b.name == "bda@1"
    assert b.price_per_page == 0.01 and t.price_per_page == 0.019
