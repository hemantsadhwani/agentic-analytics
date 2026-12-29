"""The words shown and the work behind them: who wrote the answer, what ran, what the checker found."""

from __future__ import annotations

from typing import Any, Literal

from agentic_reporting.agents.sales_chat.blocks.cells import _num_or_none
from agentic_reporting.agents.sales_chat.blocks.contract import Check, Summary, UnderstoodLine, Working


def _queries(body: dict[str, Any]) -> list[str]:
    out = [body["sql"]] if body.get("sql") else []
    second = (body.get("compare") or {}).get("second_sql")
    if second:
        out.append(second)
    if body.get("cypher"):
        out.append(body["cypher"])
    return out


def _check(body: dict[str, Any]) -> Check | None:
    c = body.get("check")
    if not isinstance(c, dict) or not isinstance(c.get("ok"), bool):
        return None
    kw: dict[str, Any] = {"ok": c["ok"]}
    if isinstance(c.get("numbers_checked"), int):
        kw["numbers_checked"] = c["numbers_checked"]
    if isinstance(c.get("unsupported"), list):
        kw["unsupported"] = [str(u) for u in c["unsupported"]]
    return Check(**kw)


def _working(body: dict[str, Any]) -> Working:
    understood = [UnderstoodLine(words=str(u.get("words") or ""), meaning=str(u.get("meaning") or ""),
                                 detail=str(u.get("detail") or ""), source=str(u.get("source") or ""))
                  for u in body.get("understood") or [] if isinstance(u, dict)]
    return Working(route=str(body.get("route") or "none"), understood=understood,
                   assumptions=[str(a) for a in body.get("assumptions") or []],
                   queries=_queries(body), tables=[str(t) for t in body.get("tables") or []],
                   tool=body.get("tool") or None, check=_check(body),
                   data_as_of=body.get("data_as_of"), model=body.get("model"),
                   cost_usd=_num_or_none(body.get("cost_usd")),
                   latency_ms=_num_or_none(body.get("latency_ms")))


WRITTEN_BY: dict[str, Literal["model", "code", "quote"]] = {
    "model": "model", "template": "code", "quote": "quote",
    "code": "code"}          # an investigation's code lines, after the model's summary failed


def _summary(text: str, answer_mode: Any, check: Check | None) -> Summary:
    """``Summary``'s three fields from the answer's ``answer_mode`` and ``check`` (see its
    docstring). The answer's ``check`` belongs to the model's last sentence; it describes the
    shown text only when the model wrote that text."""
    by = WRITTEN_BY.get(str(answer_mode)) if answer_mode else None
    if by in ("code", "quote"):
        return Summary(text=text, checked=None, written_by=by, model_text_rejected=check is not None)
    return Summary(text=text, checked=check.ok if check else None, written_by=by)
