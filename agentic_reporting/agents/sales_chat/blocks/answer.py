"""An answer body in, its blocks out: the order of the page.

``blocks_from_answer`` is pure: no model, no I/O, no clock. It reads the answer body the chat core
already returns (``demo_api.public``: what ``/api/ask`` sends) and copies values out of it. The
figures code adds are in ``figures.py``.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.blocks.charts import _chart
from agentic_reporting.agents.sales_chat.blocks.contract import (
    AnswerState,
    Choice,
    Notice,
    Question,
    Source,
    Sources,
    Table,
    Trace,
)
from agentic_reporting.agents.sales_chat.blocks.investigation import _investigation, _investigation_answer
from agentic_reporting.agents.sales_chat.blocks.working import _summary, _working

# ``blocks_from_answer`` is pure: no model, no I/O, no clock. It reads the answer body the chat
# core already returns (``demo_api.public``: what ``/api/ask`` sends) and COPIES values out of it.
# It never sums, averages, rounds or subtracts. The only number it makes is ``Bars.more`` (how
# many rows the chart leaves to the table), a row count, not a measure.

NOTICE_KIND = {"refused": "refused", "unavailable": "unavailable", "limited": "limit"}
CHOICES_AFTER = {"refused": "You could ask instead:", "not_understood": "Did you mean:",
                 "unavailable": "You could ask instead:", "limited": "You could ask instead:"}


def _choices(options: list[Any]) -> list[Choice]:
    out = []
    for o in options or []:
        if not isinstance(o, dict) or not o.get("label"):
            continue
        out.append(Choice(label=str(o["label"]),
                          question=str(o["rephrase"]) if o.get("rephrase") else None,
                          metric=str(o["metric"]) if o.get("metric") else None))
    return out


def blocks_from_answer(body: dict[str, Any], *, thread: str | None = None) -> AnswerState:
    """The blocks for one answer body, in order (ADR-0031, "Chart rules"):

    * not answered: a ``Question`` for a clarifying question; else a ``Notice`` (refused,
      unavailable, limit, or error), then a ``Question`` with the body's other ways to ask;
      ``Working`` when there is anything to show;
    * answered: ``Summary``, then at most one chart (``Tile``, ``Bars``, ``Line`` or ``Band``,
      by the result's shape), the ``Table`` whenever there are rows, ``Sources`` when documents
      were cited, and ``Working`` last;
    * an investigation (the body carries ``investigation``): ``Summary``, ``DataNotes``,
      ``Plan``, one ``Finding`` per finding, a ``Notice`` (limit) naming what did not finish,
      and ``Working`` (see ``_investigation_answer``);
    * every answer whose body carries ``trace`` ends with a ``Trace`` (ADR-0037).
    """
    state = _answer_blocks(body, thread)
    if (tr := _trace(body.get("trace"))) is not None:
        state.blocks.append(tr)
    return state


def _trace(dump: Any) -> Trace | None:
    """The body's ``trace`` as a block, or None (absent or malformed: never fails the answer)."""
    if not isinstance(dump, dict):
        return None
    from pydantic import ValidationError
    try:
        return Trace.model_validate({**dump, "type": "trace"})
    except ValidationError:
        return None


def _answer_blocks(body: dict[str, Any], thread: str | None) -> AnswerState:
    status = str(body.get("status") or "error")
    text = str(body.get("text") or "")
    blocks: list[Any] = []
    working = _working(body)
    inv = _investigation(body.get("investigation")) if status == "answered" else None
    if inv is not None:
        return _investigation_answer(body, inv, text, working, thread)
    if status != "answered":
        choices = _choices(body.get("options") or [])
        if status == "clarify":
            blocks.append(Question(text=text, choices=choices))
        else:
            blocks.append(Notice(kind=NOTICE_KIND.get(status, "error"), text=text))
            if choices:
                blocks.append(Question(text=CHOICES_AFTER.get(status, "You could ask instead:"),
                                       choices=choices))
        if (working.understood or working.assumptions or working.queries or working.tables
                or working.tool or working.check):
            blocks.append(working)
    else:
        summary = _summary(text, body.get("answer_mode"), working.check)
        if working.check is not None and summary.written_by is not None:
            working.check.used = summary.written_by == "model"
        blocks.append(summary)
        blocks += _chart(body)
        if body.get("columns") and body.get("rows"):
            blocks.append(Table(columns=list(body["columns"]), rows=list(body["rows"]),
                                truncated=bool(body.get("rows_truncated"))))
        cites = [c for c in body.get("citations") or [] if isinstance(c, dict) and c.get("id")]
        if cites:
            blocks.append(Sources(items=[Source(id=str(c["id"]), title=str(c.get("title") or c["id"]))
                                         for c in cites]))
        blocks.append(working)
    return AnswerState(status=status, question=str(body.get("question") or ""),
                       thread=thread, blocks=blocks)
