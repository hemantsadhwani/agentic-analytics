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


def test_ids_and_questions_unique_across_splits() -> None:
    both = _rows(DEV) + _rows(FINAL)
    assert len({r["id"] for r in both}) == len(both)
    assert len({r["question"].lower() for r in both}) == len(both)


def test_provenance_recorded() -> None:
    for path in (DEV, FINAL):
        assert "drafted by Claude" in json.loads(path.read_text(encoding="utf-8"))["provenance"]


def test_requests_are_schema_valid_and_answers_have_sql() -> None:
    for r in _rows(DEV) + _rows(FINAL):
        req = ReadRequest.model_validate(r["request"])
        assert req.status == r["status"]
        assert ("reference_sql" in r) == (req.status == "answer")


def test_sealed_hash_matches() -> None:
    digest = SHA.read_text(encoding="utf-8").split()[0]
    assert hashlib.sha256(FINAL.read_bytes()).hexdigest() == digest


def test_generator_never_sees_them() -> None:
    assert DEV in config.EVAL_SETS and FINAL in config.EVAL_SETS


@pytest.mark.skipif(not DB.exists(), reason="samples/adventureworks.sqlite not built")
def test_reference_sql_still_gives_expected() -> None:
    from agentic_reporting.data import run_query

    for r in _rows(DEV) + _rows(FINAL):
        if r["status"] != "answer":
            continue
        got = [[round(v, 4) if isinstance(v, float) else v for v in row]
               for row in run_query(DB, r["reference_sql"]).rows]
        assert got and got == r["expected"], r["question"]
