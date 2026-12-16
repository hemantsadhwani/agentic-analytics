"""The parser bench (``eval/parser_bench.py``) on the committed sample PDFs and captured service
outputs. Offline, $0. The bench runs twice in-process: once for the checks, once to prove the
result does not change between runs (timings aside)."""

from __future__ import annotations

import json
from typing import Any

import pytest

pytest.importorskip("pypdfium2")
pytest.importorskip("pdfplumber")

from eval import parser_bench as pb  # noqa: E402

if not pb.available():
    pytest.skip("sample documents missing (python samples/make_documents.py)", allow_module_level=True)

GATES = ("G1", "G2", "G3", "G4", "G5", "G6")
PCT = {"G1": 99, "G3": 95, "G4": 90, "G5": 95}
DENOMINATORS = {"G1": 195, "G3": 80, "G4": 31, "G5": 32}


def _no_timings(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _no_timings(v) for k, v in obj.items() if k != "seconds"}
    if isinstance(obj, list):
        return [_no_timings(v) for v in obj]
    return obj


@pytest.fixture(scope="module")
def result() -> dict[str, Any]:
    return pb.run(repeats=1)


def test_rule_is_verbatim_in_docstring_and_result(result):
    assert result["rule"] == pb.RULE
    doc = " ".join((pb.__doc__ or "").split())
    for line in pb.RULE.split("\n"):
        assert " ".join(line.split()) in doc, line


def test_structure_and_bounds(result):
    assert set(result["parsers"]) == set(pb.PARSERS)
    assert "measured_at" not in result
    json.dumps(result, sort_keys=True)                    # serialisable as written
    for name, s in result["parsers"].items():
        assert set(s["gates"]) == set(GATES), name
        for g, v in s["gates"].items():
            assert set(v) >= {"num", "den", "pass"}
            assert v["num"] >= 0
            if g in pb.HARD:
                assert v["den"] == 0 and v["pass"] == (v["num"] == 0)
            else:
                assert v["den"] == DENOMINATORS[g], (name, g)
                assert v["num"] <= v["den"], (name, g)
                assert v["pass"] == (v["num"] * 100 >= PCT[g] * v["den"]), (name, g)
        assert 0 <= s["quarantined_share"] <= 1
        assert s["cost_per_page_usd"] >= 0
        assert s["detail"]["G6"]["status"] in ("never_met", "met_and_quarantined", "kept")
        f = s["flyer"]
        for t in f["tables"].values():
            assert 0 <= t["rows_exact"] <= t["rows"]
    seconds = result["parsers"]["own"]["seconds"]
    assert all(isinstance(seconds[d], float) for d in pb.FILES)
    assert result["parsers"]["own"]["cost_per_page_usd"] == 0.0


def test_own_parser_passes_every_gate(result):
    """The designer's expectation. If this fails, report it; never weaken it."""
    own = result["parsers"]["own"]
    failed = {g: v for g, v in own["gates"].items() if not v["pass"]}
    assert not failed, failed


def test_winner_follows_from_the_rule(result):
    s = result["parsers"]
    eligible = [p for p in pb.PARSERS if all(s[p]["gates"][g]["pass"] for g in GATES)]
    if not eligible:
        assert result["decision"]["winner"] is None
        return
    cheapest = min(s[p]["cost_per_page_usd"] for p in eligible)
    tied = [p for p in eligible if s[p]["cost_per_page_usd"] == cheapest]
    want = "own" if "own" in tied else tied[0]
    assert result["decision"]["eligible"] == eligible
    assert result["decision"]["winner"] == want


def test_same_result_twice_except_timings(result):
    again = pb.run(repeats=1)
    assert _no_timings(again) == _no_timings(result)
    assert pb.markdown(again).count("| own |") == pb.markdown(result).count("| own |") == 2
