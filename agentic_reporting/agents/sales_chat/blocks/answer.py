"""An answer body in, its blocks out: the order of the page.

``blocks_from_answer`` is pure: no model, no I/O, no clock. It reads the answer body the chat core
already returns (``demo_api.public``: what ``/api/ask`` sends) and copies values out of it. The
figures code adds are in ``figures.py``.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from agentic_reporting.agents.sales_chat.blocks.charts import figure_blocks
from agentic_reporting.agents.sales_chat.blocks.contract import (
    AnswerState,
    Choice,
    Notice,
    Question,
    Source,
    Sources,
    Table,
    Trace,
    Working,
)
from agentic_reporting.agents.sales_chat.blocks.investigation import investigation_answer, read_investigation
from agentic_reporting.agents.sales_chat.blocks.working import summary_block, working_block

NOTICE_KIND = {"refused": "refused", "unavailable": "unavailable", "limited": "limit"}
CHOICES_AFTER = {"refused": "You could ask instead:", "not_understood": "Did you mean:",
                 "unavailable": "You could ask instead:", "limited": "You could ask instead:"}


def _choices(options: list[Any]) -> list[Choice]:
    """The body's other ways to ask, as buttons; an option without a label is left out."""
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
      and ``Working`` (see ``investigation_answer``);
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
    try:
        return Trace.model_validate({**dump, "type": "trace"})
    except ValidationError:
        return None


def _answer_blocks(body: dict[str, Any], thread: str | None) -> AnswerState:
    """The blocks in page order, by how the question ended (see ``blocks_from_answer``)."""
    status = str(body.get("status") or "error")
    text = str(body.get("text") or "")
    working = working_block(body)
    if status == "answered":
        inv = read_investigation(body.get("investigation"))
        if inv is not None:
            return investigation_answer(body, inv, text, working, thread)
        blocks = _answered_blocks(body, text, working)
    else:
        blocks = _not_answered_blocks(body, status, text, working)
    return AnswerState(status=status, question=str(body.get("question") or ""),
                       thread=thread, blocks=blocks)


def _not_answered_blocks(body: dict[str, Any], status: str, text: str, working: Working) -> list[Any]:
    """A question back or a notice, the other ways to ask, and the work when there is any."""
    blocks: list[Any] = []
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
    return blocks


def _answered_blocks(body: dict[str, Any], text: str, working: Working) -> list[Any]:
    """The words, the figure, the rows, the documents cited, and the work behind them."""
    blocks: list[Any] = [summary_block(text, body.get("answer_mode"), working), *figure_blocks(body)]
    if body.get("columns") and body.get("rows"):
        blocks.append(Table(columns=list(body["columns"]), rows=list(body["rows"]),
                            truncated=bool(body.get("rows_truncated"))))
    cites = [c for c in body.get("citations") or [] if isinstance(c, dict) and c.get("id")]
    if cites:
        blocks.append(Sources(items=[Source(id=str(c["id"]), title=str(c.get("title") or c["id"]))
                                     for c in cites]))
    blocks.append(working)
    return blocks
