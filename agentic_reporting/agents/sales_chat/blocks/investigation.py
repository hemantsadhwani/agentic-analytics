"""The blocks of an investigation: the plan, one finding per task, and what did not finish."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.blocks.contract import (
    AnswerState,
    DataNotes,
    Finding,
    Notice,
    Plan,
    PlanTask,
    ReviewTarget,
    Source,
    Table,
    Working,
)
from agentic_reporting.agents.sales_chat.blocks.working import _summary

UNFINISHED = "Not finished, so not in the answer: "


def _investigation(dump: Any) -> Any:
    """The body's ``investigation`` as a ``WireInvestigation``, or None (absent or malformed:
    the answer is then drawn as any other answer, never failed for its progress shape)."""
    if not isinstance(dump, dict):
        return None
    from pydantic import ValidationError

    from agentic_reporting.agents.investigation.wire import WireInvestigation
    try:
        return WireInvestigation.model_validate(dump)
    except ValidationError:
        return None


def _plan(inv: Any) -> Plan:
    return Plan(status=inv.status, plan_by=inv.plan_source, plan_note=inv.plan_note, ms=inv.ms,
                understood=list(inv.understood), model_calls=inv.model_calls, cost_usd=inv.cost_usd,
                tasks=[PlanTask(id=t.id, agent=t.agent, label=t.label, ask=t.ask, round=t.round,
                                status=t.status, steps=list(t.steps), ms=t.ms, note=t.note)
                       for t in inv.tasks])


def _findings(inv: Any) -> list[Finding]:
    from agentic_reporting.agents.investigation.wire import AGENT_LABEL
    return [Finding(task_id=f.task_id, agent=f.agent, agent_label=AGENT_LABEL.get(f.agent, f.agent),
                    title=f.title, status=f.status, lines=list(f.lines),
                    table=Table(columns=list(f.table.columns), rows=[list(r) for r in f.table.rows])
                    if f.table is not None else None,
                    sources=[Source(id=s.id, title=s.title) for s in f.sources],
                    queries=list(f.queries), checked=f.checked, note=f.note,
                    review_target=ReviewTarget(series_id=f.review_target.series_id,
                                               periods=list(f.review_target.periods))
                    if f.review_target is not None else None)
            for f in inv.findings]


def _investigation_answer(body: dict[str, Any], inv: Any, text: str, working: Working,
                          thread: str | None) -> AnswerState:
    """``Summary`` (who wrote it, checked or not, as on every route), ``DataNotes`` (the code's
    completeness verdict, above everything the agents found), ``Plan``, one ``Finding`` per
    finding, a ``Notice`` of kind ``limit`` when a cap or the deadline cut something off, and
    ``Working`` (route ``investigate``, every finding's queries, the check on the summary)."""
    summary = _summary(text, body.get("answer_mode"), working.check)
    if working.check is not None and summary.written_by is not None:
        working.check.used = summary.written_by == "model"
    queries: list[str] = []
    for q in [*working.queries, *(q for f in inv.findings for q in f.queries)]:
        if q and q not in queries:
            queries.append(q)
    working.queries = queries
    working.route = str(body.get("route") or "investigate")
    blocks: list[Any] = [summary]
    if inv.data_notes:
        blocks.append(DataNotes(items=list(inv.data_notes)))
    blocks.append(_plan(inv))
    blocks += _findings(inv)
    if inv.unfinished:
        blocks.append(Notice(kind="limit", text=UNFINISHED + "; ".join(inv.unfinished) + "."))
    blocks.append(working)
    return AnswerState(status=str(body.get("status") or "answered"),
                       question=str(body.get("question") or inv.question), thread=thread,
                       blocks=blocks)


def blocks_from_investigation(dump: dict[str, Any], question: str | None = None,
                              thread: str | None = None) -> AnswerState:
    """A progress snapshot while an investigation runs (status ``working``): the ``Plan`` and
    the findings so far, nothing else. No summary and no data notes: nothing is drawn before
    the checker passed it except the plan and the code-written findings (each finding reaches
    the wire only after the code checker read it). Raises on a malformed dump; the stream
    skips that snapshot."""
    from agentic_reporting.agents.investigation.wire import WireInvestigation
    inv = WireInvestigation.model_validate(dump)
    return AnswerState(status="working", question=question or inv.question, thread=thread,
                       blocks=[_plan(inv), *_findings(inv)])
