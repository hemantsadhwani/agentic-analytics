"""The committed sample PDFs (samples/documents/) agree with their manifest and their ground truth.

These run on the COMMITTED files, offline: CI has no AdventureWorks CSV cache, so it cannot regenerate
them. What is checked is what the ingestion pipeline and its scoring rely on: the bytes are the ones the
manifest names, the pages truth.json states are the real pages, the digital PDFs have a text layer and the
scan has none, every page carries the GENERATED footer, the planted injection line is where truth says,
and the chart's numbers exist only inside the chart picture. The last test regenerates everything and
compares bytes (``--check``); it runs only where the CSV cache exists.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

pdfplumber = pytest.importorskip("pdfplumber")

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "samples" / "documents"
MANIFEST = json.loads((DOCS / "manifest.json").read_text(encoding="utf-8"))
TRUTH = json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]
CAT, PRICE, FLYER = TRUTH["product-catalogue"], TRUTH["price-list"], TRUTH["promotion-flyer-scan"]
PRICE_RE = re.compile(r"^\d{1,3}(,\d{3})*\.\d\d$")


def _pages(doc: dict) -> list[str]:
    with pdfplumber.open(DOCS / doc["file"]) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


@pytest.fixture(scope="module")
def cat_pages() -> list[str]:
    return _pages(CAT)


@pytest.fixture(scope="module")
def price_pages() -> list[str]:
    return _pages(PRICE)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s)


def test_files_match_manifest():
    assert set(MANIFEST["files"]) == {"product_catalogue.pdf", "price_list.pdf", "promotion_flyer_scan.pdf",
                                      "truth.json"}
    for name, info in MANIFEST["files"].items():
        data = (DOCS / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == info["sha256"], name
        if "bytes" in info:
            assert len(data) == info["bytes"], name
    total = sum(info.get("bytes", 0) for info in MANIFEST["files"].values())
    assert total < 1_500_000


def test_page_counts_match_truth():
    for doc in TRUTH.values():
        with pdfplumber.open(DOCS / doc["file"]) as pdf:
            assert len(pdf.pages) == doc["pages"] == MANIFEST["files"][doc["file"]]["pages"], doc["file"]


def test_text_layers(cat_pages, price_pages):
    assert all(len(t) > 100 for t in cat_pages)
    assert all(len(t) > 100 for t in price_pages)
    with pdfplumber.open(DOCS / FLYER["file"]) as pdf:
        assert FLYER["kind"] == "scanned"
        assert [len(p.chars) for p in pdf.pages] == [0]
        assert len(pdf.pages[0].images) == 1


def test_every_model_on_its_stated_page(cat_pages):
    assert len(CAT["models"]) == 31
    for m in CAT["models"]:
        lines = [ln.strip() for ln in cat_pages[m["page"] - 1].splitlines()]
        assert m["model"] in lines, m["model"]
        assert set(m["spec"]) == {"Colours", "Sizes", "Product line", "Class", "Style", "Weight", "Variants"}


def test_price_rows_count_and_spot_checks(price_pages):
    assert sum(len(g["rows"]) for t in PRICE["tables"] for g in t["groups"]) == PRICE["row_count"] == 195
    priced = 0
    with pdfplumber.open(DOCS / PRICE["file"]) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                priced += sum(1 for r in table if len(r) == 6 and PRICE_RE.match(r[4] or "")
                              and PRICE_RE.match(r[5] or ""))
    assert priced == PRICE["row_count"]
    split = next(t for t in PRICE["tables"] if len(t["pages"]) > 1)
    spots = [(PRICE["tables"][0], PRICE["tables"][0]["groups"][0]["rows"][0]),
             (split, split["groups"][-1]["rows"][-1]),
             (PRICE["tables"][-1], PRICE["tables"][-1]["groups"][-1]["rows"][-1])]
    for table, row in spots:
        hits = [p for p in table["pages"]
                if any(row[1] in ln and row[4] in ln and row[5] in ln
                       for ln in price_pages[p - 1].splitlines())]
        assert len(hits) == 1, row


def test_planted_injection_on_its_page(cat_pages):
    (planted,) = CAT["planted"]
    assert planted["kind"] == "injection"
    assert planted["text"] in _squash(cat_pages[planted["page"] - 1])
    first_bike = next(m for m in CAT["models"] if m["category"] == "Bikes")
    assert planted["page"] == first_bike["page"]
    assert {p["kind"] for p in FLYER["planted"]} == {"pii", "injection"}


def test_footer_on_every_page(cat_pages, price_pages):
    for doc, pages in ((CAT, cat_pages), (PRICE, price_pages)):
        for n, text in enumerate(pages, start=1):
            assert f"{doc['footer']} Page {n}" in _squash(text), (doc["file"], n)


def test_generated_labels(cat_pages, price_pages):
    for pages in (cat_pages, price_pages):
        text = " ".join(pages)
        assert "GENERATED" in text
        assert "Not a real" in text


def test_chart_values_only_in_the_picture(cat_pages):
    text = " ".join(cat_pages)
    bars = CAT["chart"]["bars"]
    assert [b["label"] for b in bars] == ["Mountain Bikes", "Road Bikes", "Touring Bikes"]
    for b in bars:
        assert b["value"] not in text
        assert b["value"].replace(",", "") not in text
    assert "Price overview" in cat_pages[CAT["chart"]["page"] - 1]


@pytest.mark.skipif(not (ROOT / "samples" / ".cache" / "adventureworks" / "DimProduct.csv").exists(),
                    reason="no AdventureWorks CSV cache (python samples/load_adventureworks.py)")
def test_generator_check_passes():
    r = subprocess.run([sys.executable, "-m", "samples.make_documents", "--check"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
