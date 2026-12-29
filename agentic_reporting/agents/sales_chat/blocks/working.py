"""The words shown and the work behind them: who wrote the answer, what ran, what the checker found."""

from __future__ import annotations

from typing import Any, Literal

from agentic_reporting.agents.sales_chat.blocks.cells import number_or_none
from agentic_reporting.agents.sales_chat.blocks.contract import Check, Summary, UnderstoodLine, Working


def _queries(body: dict[str, Any]) -> list[str]:
    """The SQL and Cypher that ran, in order."""
    out = [body["sql"]] if body.get("sql") else []
    second = (body.get("compare") or {}).get("second_sql")
    if second:
        out.append(second)
    if body.get("cypher"):
        out.append(body["cypher"])
    return out


def _check(body: dict[str, Any]) -> Check | None:
    """The checker's verdict, when the body carries a well-formed one."""
    c = body.get("check")
    if not isinstance(c, dict) or not isinstance(c.get("ok"), bool):
        return None
    kw: dict[str, Any] = {"ok": c["ok"]}
    if isinstance(c.get("numbers_checked"), int):
        kw["numbers_checked"] = c["numbers_checked"]
    if isinstance(c.get("unsupported"), list):
        kw["unsupported"] = [str(u) for u in c["unsupported"]]
    return Check(**kw)


def working_block(body: dict[str, Any]) -> Working:
    """How the question was read, what ran, and what the checker found."""
    understood = [UnderstoodLine(words=str(u.get("words") or ""), meaning=str(u.get("meaning") or ""),
                                 detail=str(u.get("detail") or ""), source=str(u.get("source") or ""))
                  for u in body.get("understood") or [] if isinstance(u, dict)]
    return Working(route=str(body.get("route") or "none"), understood=understood,
                   assumptions=[str(a) for a in body.get("assumptions") or []],
                   queries=_queries(body), tables=[str(t) for t in body.get("tables") or []],
                   tool=body.get("tool") or None, check=_check(body),
                   data_as_of=body.get("data_as_of"), model=body.get("model"),
                   cost_usd=number_or_none(body.get("cost_usd")),
                   latency_ms=number_or_none(body.get("latency_ms")))


WRITTEN_BY: dict[str, Literal["model", "code", "quote"]] = {
    "model": "model", "template": "code", "quote": "quote",
    "code": "code"}          # an investigation's code lines, after the model's summary failed


def summary_block(text: str, answer_mode: Any, working: Working) -> Summary:
    """``Summary``'s three fields from the answer's ``answer_mode`` and check (see its docstring),
    and in ``working`` whether the checked sentence is the one shown (``Check.used``). The check
    belongs to the model's last sentence; it describes the shown text only when the model wrote it."""
    by = WRITTEN_BY.get(str(answer_mode)) if answer_mode else None
    check = working.check
    if check is not None and by is not None:
        check.used = by == "model"
    if by in ("code", "quote"):
        return Summary(text=text, checked=None, written_by=by, model_text_rejected=check is not None)
    return Summary(text=text, checked=check.ok if check else None, written_by=by)
