"""The plain-words test sets for the question reader (ADR-0032, phase 3)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from finetuning.reader import config
from finetuning.reader.schema import ReadRequest

HERE = Path(__file__).resolve().parents[1] / "eval" / "datasets" / "golden"
DEV = HERE / "chat_plain_dev_adventureworks.json"
FINAL = HERE / "chat_plain_final_adventureworks.json"
SHA = HERE / "chat_plain_final_adventureworks.sha256"
FINAL2 = config.FINAL2                       # the second sealed set (the first is spent)
SHA2 = FINAL2.with_suffix(".sha256")
DB = Path(__file__).resolve().parents[1] / "samples" / "adventureworks.sqlite"


def _rows(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


def test_counts_and_status_mix() -> None:
    dev, final = _rows(DEV), _rows(FINAL)
    assert (len(dev), len(final)) == (60, 140)
    both = dev + final
    refuse = sum(r["status"] == "refuse" for r in both) / len(both)
    ask = sum(r["status"] == "ask_back" for r in both) / len(both)
    assert 0.12 <= refuse <= 0.18 and 0.03 <= ask <= 0.07


def test_final2_counts_and_status_mix() -> None:
    rows = _rows(FINAL2)
    assert len(rows) == 140
    counts = {s: sum(r["status"] == s for r in rows) for s in ("answer", "ask_back", "refuse")}
    assert counts == {"answer": 112, "ask_back": 7, "refuse": 21}      # the same mix as the first sealed set
    assert json.loads(FINAL2.read_text(encoding="utf-8"))["split"] == "final2"


def test_ids_and_questions_unique_across_splits() -> None:
    both = _rows(DEV) + _rows(FINAL) + _rows(FINAL2)
    assert len({r["id"] for r in both}) == len(both)
    assert len({r["question"].lower() for r in both}) == len(both)


def test_provenance_recorded() -> None:
    for path in (DEV, FINAL):
        assert "drafted by Claude" in json.loads(path.read_text(encoding="utf-8"))["provenance"]
    assert json.loads(FINAL2.read_text(encoding="utf-8"))["provenance"] == (
        "written by Claude on 10 Dec 2026 after the first sealed set was spent; "
        "never shown to a model before its one run")


def test_requests_are_schema_valid_and_answers_have_sql() -> None:
    for r in _rows(DEV) + _rows(FINAL) + _rows(FINAL2):
        req = ReadRequest.model_validate(r["request"])
        assert req.status == r["status"]
        assert ("reference_sql" in r) == (req.status == "answer")


def test_sealed_hash_matches() -> None:
    digest = SHA.read_text(encoding="utf-8").split()[0]
    assert hashlib.sha256(FINAL.read_bytes()).hexdigest() == digest


def test_final2_sealed_hash_matches() -> None:
    digest, name = SHA2.read_text(encoding="utf-8").split()
    assert name == FINAL2.name
    assert hashlib.sha256(FINAL2.read_bytes()).hexdigest() == digest


def test_generator_never_sees_them() -> None:
    assert DEV in config.EVAL_SETS and FINAL in config.EVAL_SETS and FINAL2 in config.EVAL_SETS


@pytest.mark.skipif(not DB.exists(), reason="samples/adventureworks.sqlite not built")
def test_reference_sql_still_gives_expected() -> None:
    from agentic_reporting.data.query import run_query

    for r in _rows(DEV) + _rows(FINAL) + _rows(FINAL2):
        if r["status"] != "answer":
            continue
        got = [[round(v, 4) if isinstance(v, float) else v for v in row]
               for row in run_query(DB, r["reference_sql"]).rows]
        assert got and got == r["expected"], r["question"]


@pytest.mark.skipif(not DB.exists(), reason="samples/adventureworks.sqlite not built")
def test_final2_labels_pass_the_checks() -> None:
    """Every final2 label passes the generator's own checks, and its dates equal timeframe's."""
    from agentic_reporting.agents.sales_chat.timeframe import resolve, resolve_two
    from eval.datasets.golden.make_chat_plain import ANCHORS
    from finetuning.reader import vocab
    from finetuning.reader.verify import check

    voc = vocab.load(DB)
    for r in _rows(FINAL2):
        req = ReadRequest.model_validate(r["request"])
        assert check(r["question"], req, voc) is None, r["question"]
        if r["status"] != "answer" or not req.time:
            continue
        anchor = ANCHORS[r["expected_tables"][0]]
        if req.compare:
            two = resolve_two(r["question"], anchor)
            assert two and two.relation == r["expected_compare"]["relation"], r["question"]
            assert [two.primary.start, two.primary.end] == r["expected_time"], r["question"]
            assert [two.second.start, two.second.end] == r["expected_compare"]["second"], r["question"]
        else:
            one = resolve(r["question"], anchor)
            assert one and [one.start, one.end] == r["expected_time"], r["question"]
