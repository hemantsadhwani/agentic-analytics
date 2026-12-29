"""Blocks for a "why did it change" investigation (ADR-0035), offline.

What is proved here:

* the final answer is drawn in a fixed order: ``Summary`` (who wrote it, checked or not), the
  code's ``DataNotes``, the ``Plan``, one ``Finding`` per finding, a ``Notice`` naming what did not
  finish, and ``Working`` (route ``investigate``, every finding's query, the check on the summary);
* every value is copied from the answer's ``investigation``: no block holds a number the wire
  did not carry;
* the progress snapshot (status ``working``) holds the plan and the findings so far only: no
  summary, no data notes, nothing the checker has not passed;
* a code-written answer (the model's summary failed) is labelled ``code``, never "checked";
* a malformed ``investigation`` never fails the answer: it is drawn as any other answer;
* the schema the page is generated from carries the three new blocks;
* any other answer is unchanged (no ``investigation`` key, same blocks as before).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from investigation_fixture import DATA_NOTES, Q_DEC, SUMMARY, answer_body, by_channel, wire

from agentic_reporting.agents.sales_chat.blocks import (
    AnswerState,
    DataNotes,
    Finding,
    Notice,
    Plan,
    Summary,
    Working,
    blocks_from_answer,
    blocks_from_investigation,
    schema,
)


def kinds(state: AnswerState) -> list[str]:
    return [b.type for b in state.blocks]


def numbers(x: Any) -> set[float]:
    out: set[float] = set()
    if isinstance(x, bool) or x is None:
        return out
    if isinstance(x, int | float):
        out.add(float(x))
    elif isinstance(x, dict):
        for v in x.values():
            out |= numbers(v)
    elif isinstance(x, list | tuple):
        for v in x:
            out |= numbers(v)
    return out


def test_final_answer_order_and_values():
    body = answer_body()
    s = blocks_from_answer(body)
    assert kinds(s) == ["summary", "data_notes", "plan", "finding", "finding", "finding", "working"]
    summary, notes, plan = s.blocks[0], s.blocks[1], s.blocks[2]
    assert isinstance(summary, Summary) and summary.text == SUMMARY
    assert summary.written_by == "model" and summary.checked is True
    assert isinstance(notes, DataNotes) and notes.items == DATA_NOTES
    assert isinstance(plan, Plan) and plan.plan_by == "planner" and plan.status == "done"
    assert [t.id for t in plan.tasks] == ["t1", "t2", "t3", "t4"]
    assert [t.round for t in plan.tasks] == [1, 1, 1, 2]
    assert plan.tasks[0].label == "Sales analyst"
    assert plan.tasks[0].steps == ["by channel", "by product category"]
    assert (plan.model_calls, plan.cost_usd, plan.ms) == (9, 0.00636, 7414)
    f = s.blocks[3]
    assert isinstance(f, Finding) and f.agent == "sales" and f.agent_label == "Sales analyst"
    assert f.lines == by_channel().lines and f.checked is True and f.status == "ok"
    assert f.table is not None and f.table.columns[0] == "channel" and f.table.rows[0][0] == "Reseller"
    docs = s.blocks[5]
    assert isinstance(docs, Finding) and docs.sources[0].id.startswith("data_note:")
    w = s.blocks[-1]
    assert isinstance(w, Working) and w.route == "investigate"
    assert w.check is not None and w.check.ok and w.check.used is True
    assert len(w.queries) == 4 and len(set(w.queries)) == 4          # every finding's, once each
    assert w.model == "bedrock-converse/deepseek.v3.2" and w.latency_ms == 7709
    AnswerState.model_validate(s.model_dump())


def test_no_number_that_the_body_did_not_carry():
    body = answer_body()
    s = blocks_from_answer(body)
    allowed = numbers(body)
    for b in s.blocks:
        extra = numbers(b.model_dump()) - allowed
        assert not extra, (b.type, extra)


def test_code_written_answer_is_never_labelled_checked():
    s = blocks_from_answer(answer_body(answer_mode="code", check_ok=False))
    summary, working = s.blocks[0], s.blocks[-1]
    assert isinstance(summary, Summary) and summary.written_by == "code" and summary.checked is None
    assert summary.model_text_rejected is True
    assert isinstance(working, Working) and working.check is not None and working.check.used is False


def test_unfinished_is_a_limit_notice_before_the_working():
    inv = wire(status="partial", unfinished=["Documents (t3): did not finish within 15 s"],
               states={"t1": "done", "t2": "done", "t3": "failed"})
    s = blocks_from_answer(answer_body(inv))
    assert kinds(s)[-2:] == ["notice", "working"]
    n = s.blocks[-2]
    assert isinstance(n, Notice) and n.kind == "limit" and "Documents (t3)" in n.text
    plan = next(b for b in s.blocks if isinstance(b, Plan))
    assert plan.status == "partial" and plan.tasks[2].status == "failed"


def test_standard_plan_and_no_data_notes():
    inv = wire(plan_source="standard")
    inv.data_notes = []
    s = blocks_from_answer(answer_body(inv))
    assert "data_notes" not in kinds(s)
    assert next(b for b in s.blocks if isinstance(b, Plan)).plan_by == "standard"


def test_progress_snapshot_is_the_plan_and_the_findings_so_far():
    # planned, nothing run yet
    inv = wire(status="running", states={"t1": "queued", "t2": "queued", "t3": "queued"}, findings=[])
    s = blocks_from_investigation(inv.model_dump(), Q_DEC)
    assert s.status == "working" and kinds(s) == ["plan"] and s.question == Q_DEC
    # one task done: its finding appears; no summary, no data notes, no working
    inv = wire(status="running", states={"t1": "done", "t2": "running", "t3": "running"},
               findings=[by_channel()])
    s = blocks_from_investigation(inv.model_dump(), thread="th-9")
    assert kinds(s) == ["plan", "finding"] and s.thread == "th-9" and s.question == Q_DEC
    assert [t.status for t in s.blocks[0].tasks] == ["done", "running", "running"]  # type: ignore[union-attr]
    AnswerState.model_validate(s.model_dump())


def test_progress_snapshot_refuses_a_malformed_dump():
    with pytest.raises(ValueError):
        blocks_from_investigation({"id": "x", "status": "nonsense", "question": "q"})


def test_a_malformed_investigation_draws_as_a_plain_answer():
    body = answer_body()
    body["investigation"] = {"id": "x", "status": "nonsense"}
    s = blocks_from_answer(body)
    assert kinds(s) == ["summary", "working"] and s.blocks[0].text == SUMMARY  # type: ignore[union-attr]


def test_other_answers_are_unchanged():
    body = answer_body()
    body.pop("investigation")
    body["route"] = "sql"
    s = blocks_from_answer(body)
    assert kinds(s) == ["summary", "working"]
    assert s.blocks[-1].queries == []  # type: ignore[union-attr]


def test_the_schema_carries_the_new_blocks():
    defs = schema()["$defs"]
    for name in ("Plan", "PlanTask", "Finding", "DataNotes"):
        assert name in defs, name
        assert defs[name].get("additionalProperties") is False, name
    mapping = json.dumps(schema())
    for t in ('"plan"', '"finding"', '"data_notes"'):
        assert t in mapping
