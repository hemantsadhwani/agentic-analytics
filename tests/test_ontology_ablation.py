"""The ontology ablation's scoring and plumbing (offline; the real run is eval/results/)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from eval import ontology_ablation as ab

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"
ANSWERED = {"expected_status": "answered", "question": "q",
            "expected_filters": {"DimSalesTerritory.SalesTerritoryRegion": ["Canada"]},
            "expected": [["Canada", 100.0]]}


def aw() -> Path:
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built (python samples/load_adventureworks.py)")
    return AW


@pytest.mark.parametrize(("exp", "status", "sql", "correct", "want"), [
    ("answered", "answered", "... = 'Canada'", True, "right"),
    ("answered", "answered", "SELECT SUM(x) FROM t", False, "dropped a filter"),
    ("answered", "answered", "... = 'canada'", False, "wrong number"),
    ("answered", "clarify", None, False, "did not answer"),
    ("answered", "error", "SELECT", False, "SQL error"),
    ("clarify", "answered", "SELECT", False, "picked one meaning"),
    ("clarify", "clarify", None, False, "right"),
    ("refused", "answered", "SELECT", False, "answered, should refuse"),
    ("not_understood", "refused", None, False, "right"),
])
def test_label(exp: str, status: str, sql: str | None, correct: bool, want: str) -> None:
    q = {**ANSWERED, "expected_status": exp}
    assert ab.label(q, status, sql, correct) == want


def test_lenient_match_leans_towards_the_prompt_arms() -> None:
    by_month = {"expected_status": "answered", "question": "q",
                "expected": [["2013-01", 10.0], ["2013-02", 20.0]]}
    assert ab.lenient_match([["2013-01", 10.0], ["2013-02", 20.0]], by_month) == "exact"
    assert ab.lenient_match([["January", 10.0], ["February", 20.0]], by_month) == "numbers"
    assert ab.lenient_match([["January", 10.0], ["February", 21.0]], by_month) is None
    assert ab.lenient_match([], by_month) is None


def test_two_periods_need_both_values_in_columns_or_rows() -> None:
    q = {"expected_status": "answered", "question": "q", "expected_metric": "total_sales",
         "expected": [["Canada", 120.0]], "expected_earlier": [["Canada", 100.0]],
         "expected_compare": {"relation": "year_earlier"}}
    assert ab.relaxed_rows(q) == [["Canada", 120.0, 100.0]]
    assert ab.lenient_match([["Canada", 120.0, 100.0]], q) == "exact"
    assert ab.lenient_match([["2013", 120.0], ["2012", 100.0]], q) == "spread"
    assert ab.lenient_match([["Canada", 120.0]], q) is None     # one period only


def test_arm_b_is_told_the_definitions_and_arm_a_is_not() -> None:
    aw()
    a, b = ab.system_prompt("A"), ab.system_prompt("B")
    assert "BUSINESS DEFINITIONS" not in a and "BUSINESS DEFINITIONS" in b
    assert "FactSales(" in a and "DimReseller(" in a             # every table, both arms
    for needle in ("total_gross_margin", "Margin in dollars", "ONLY safe joins",
                   "complete only up to the earliest, 2013-11-29", "rolls up to"):
        assert needle in b, needle


def test_fake_run_scores_every_question(tmp_path: Path) -> None:
    aw()
    out = tmp_path / "abl.json"
    assert ab.main(["--fake", "--out", str(out)]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    n = d["questions"]
    assert {r["arm"] for r in d["results"]} == {"A", "B", "C"}
    assert all(d["summary"][arm]["results"] == n for arm in "ABC")
    assert d["summary"]["C"]["right"] == n                     # the product on its golden set
    assert d["summary"]["C"]["wrong answers"] == 0
