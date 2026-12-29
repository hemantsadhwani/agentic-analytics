"""The compiler (ADR-0032): SQL written by code from a checked reading, on the golden questions.

``tests/data/reader_golden_readings.json`` holds one reading per answered golden chat question
(derived once from the word matcher and the reference SQL, then frozen). Two checks:

* **compiler, 27/27**: the matcher's link for each question, given the reading's group-by and
  ranking, compiles to SQL whose rows equal the golden rows (two-period questions through the
  same date swap and comparison as model-written SQL);
* **reader path, 25/27**: the reading itself goes through ``check_request`` → ``to_link`` →
  compile → the guarded run, as a tuned reader's output would. The other two questions cannot
  be written in request schema v1 (a "separate" second period; a comparison with no words
  for the first period) and must fall back to today's answer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentic_reporting.agents.sales_chat.read_request import ReadRequest

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "samples" / "adventureworks.sqlite"
READINGS = ROOT / "tests" / "data" / "reader_golden_readings.json"

pytestmark = pytest.mark.skipif(not DB.is_file(), reason="samples/adventureworks.sqlite missing")


def _golden() -> dict[str, dict]:
    from eval.chat_eval import GOLDEN
    return {q["question"]: q for q in json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]
            if q["expected_status"] == "answered"}


def _readings() -> list[dict]:
    return json.loads(READINGS.read_text(encoding="utf-8"))["readings"]


def _matcher_link(question: str, metric: str | None):
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.chat.words import TOP_N_RE, _time_words, _without_spans
    from agentic_reporting.data.schema_graph import link
    g, idx = knowledge(DB)
    matches = idx.match(question)
    rest = _without_spans(question, [(m.start, m.end) for m in matches])
    explained = idx.explained(matches) | _time_words(rest)
    explained |= {m.group(1) for m in TOP_N_RE.finditer(question)}
    lr = link(question, g, metric=metric, filter_columns=[m.column for m in matches],
              explained_words=explained)
    return g, idx, lr, matches, rest


def test_fixture_covers_every_answered_golden_question() -> None:
    assert {r["question"] for r in _readings()} == set(_golden())
    assert sum(r["v1"] for r in _readings()) == 25


@pytest.mark.parametrize("reading", _readings(), ids=lambda r: r["question"][:48])
def test_compiler_matches_golden_rows(reading: dict) -> None:
    from agentic_reporting.agents.sales_chat.chat import Asked, Warehouse
    from agentic_reporting.agents.sales_chat.chat.sql_answer import answer_from_sql
    from agentic_reporting.core.providers.fake import FactsFakeProvider
    from eval.chat_eval import expected_rows, rows_match
    q = _golden()[reading["question"]]
    g, idx, lr, matches, rest = _matcher_link(q["question"], q.get("metric"))
    req = reading["request"]
    lr.dimensions = [{"phrase": c, "column": c, "label": c} for c in req["group_by"]]
    lr.rank = req["rank"]
    a = answer_from_sql(Warehouse(DB, g, idx), Asked(q["question"], lr, matches, rest), None,
                        FactsFakeProvider(), compiled=True)
    assert a.status == "answered", a.text
    assert a.model == "code/sql_compile"
    assert rows_match(a.rows, expected_rows(q)), (a.sql, a.rows, expected_rows(q))


@pytest.mark.parametrize("reading", _readings(), ids=lambda r: r["question"][:48])
def test_reader_path_matches_golden_rows(reading: dict) -> None:
    from agentic_reporting.agents.sales_chat.chat import Warehouse, knowledge
    from agentic_reporting.agents.sales_chat.chat.routing import _reader_answer
    from agentic_reporting.agents.sales_chat.plain_json import FakeReaderProvider, PlainJSONReader
    from agentic_reporting.core.providers.fake import FactsFakeProvider
    from eval.chat_eval import expected_rows, rows_match
    q = _golden()[reading["question"]]
    g, idx = knowledge(DB)
    if not reading["v1"]:
        with pytest.raises(ValueError):
            ReadRequest.model_validate(reading["request"])
        return
    req = ReadRequest.model_validate(reading["request"])
    reader = PlainJSONReader(FakeReaderProvider({q["question"]: req}))
    a, r = _reader_answer(q["question"], Warehouse(DB, g, idx), reader, FactsFakeProvider())
    assert a is not None, (r.outcome, r.problems)
    assert r.outcome == "answered"
    assert rows_match(a.rows, expected_rows(q)), (a.sql, a.rows)
    assert a.understood[0]["source"] == "model reading, checked"
    # the same filters and dates the matcher resolved: the reading changed nothing else
    want = {k: sorted(v) for k, v in q["expected_filters"].items()}
    assert {f["column"]: sorted(f["values"]) for f in a.filters} == want
    assert ([a.time_range["start"], a.time_range["end"]] if a.time_range else None) == \
        q["expected_time"]


def test_compiled_sql_is_held_to_the_writer_rules() -> None:
    from agentic_reporting.agents.sales_chat.sql_compile import compile_sql, compile_written
    from agentic_reporting.agents.sales_chat.sql_writer import SQLRefused
    q = "Top 5 products by internet sales in 2013"
    g, idx, lr, matches, rest = _matcher_link(q, None)
    lr.dimensions = [{"phrase": "product", "column": "DimProduct.EnglishProductName",
                      "label": "product"}]
    lr.rank = {"order": "bottom", "n": 3}
    sql = compile_sql(lr)
    assert "ORDER BY 2 ASC LIMIT 3" in sql and "GROUP BY 1" in sql
    assert "ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales" in sql
    lr.filters = [{"column": "DimProduct.Color", "values": ["Black"]}]
    lr.time_range = {"column": "FactInternetSales.OrderDate", "start": "2013-01-01",
                     "end": "2013-12-31"}
    assert "DimProduct.Color = 'Black'" in compile_written(lr).sql
    lr.metrics = []
    with pytest.raises(SQLRefused):
        compile_sql(lr)
