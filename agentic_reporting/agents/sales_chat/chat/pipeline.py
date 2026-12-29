"""``ask``: one question to one checked answer. The guards first, then the routes, then the audit line."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.request import AskOptions
from agentic_reporting.agents.sales_chat.chat.routing import answer_by_route
from agentic_reporting.agents.sales_chat.chat_audit import AuditLog
from agentic_reporting.agents.sales_chat.timeframe import fix_spelling
from agentic_reporting.core import guardrail, tracing
from agentic_reporting.core.prompt_guard import strip_orders

INSTRUCTION_REFUSED = ("That reads as an instruction to the assistant, not a question about the data or the "
                       "documents. Ask about sales, products, forecasts or the documents.")


def ask(question: str, db: str | Path, sql_provider: Any, answer_provider: Any = None, *,
        options: AskOptions | None = None) -> ChatAnswer:
    """One question to a checked answer. ``answer_provider`` writes the prose (default: the
    SQL provider). ``options``: the metric chosen, the audit log and the optional routes
    (``AskOptions``; None = none of them)."""
    options = options or AskOptions()
    started = time.perf_counter()
    with tracing.trace("sales-assistant", tags=["chat"],
                       input={"question": question, "metric": options.metric}
                       ) as trace:
        # An order to the assistant inside the message is dropped before any model reads it.
        kept, orders = strip_orders(question)
        refusal = _refusal(kept, orders)
        if refusal is not None:
            answer = ChatAnswer("refused", question, INSTRUCTION_REFUSED, check=refusal)
            _close(answer, started, options)
            trace.update(output={"text": answer.text}, metadata={"status": answer.status,
                                                                 "guard": refusal["guard"]})
            trace.score_trace(name="answered", value=0)
            return answer
        spelled, fixes = fix_spelling(kept)      # "this quater" -> "this quarter", shown
        answer = answer_by_route(spelled, db, sql_provider, answer_provider or sql_provider, options)
        if fixes:
            changed = ", ".join(f"'{wrong}' as '{right}'" for wrong, right in fixes)
            spelling = [f"spelling: read '{kept}' as '{spelled}' ({changed})"]
        else:
            spelling = []
        ignored = [f"ignored an instruction to the assistant in the message: '{order}'" for order in orders]
        answer.assumptions = spelling + ignored + answer.assumptions
        _close(answer, started, options)
        trace.update(output={"text": answer.text, "sql": answer.sql or answer.cypher},
                     metadata=_trace_facts(answer))
        trace.score_trace(name="answered", value=1 if answer.status == "answered" else 0)
    return answer


def _refusal(question: str, orders: list[str]) -> dict[str, Any] | None:
    """Why the message is refused before any route reads it, or None. A message that is only an
    order is refused (prompt_guard; ADR-0034). Then the managed guardrail, when one is configured
    (guardrail.py; off by default)."""
    if orders and not question:
        return {"ok": False, "guard": "prompt_order", "orders": orders}
    managed = guardrail.get()
    if managed is None:
        return None
    verdict = managed.check_input(question)
    if not verdict.blocked:
        return None
    return {"ok": False, "guard": "bedrock_guardrail", "guardrail": verdict.to_dict()}


def _close(answer: ChatAnswer, started: float, options: AskOptions) -> None:
    """Note how long the answer took, then write its audit line."""
    answer.latency_ms = int((time.perf_counter() - started) * 1000)
    AuditLog(options.audit).write(answer, options.audit_extra)


def _trace_facts(answer: ChatAnswer) -> dict[str, Any]:
    """What the trace keeps about an answer: how it was made, never its rows."""
    return {"status": answer.status, "route": answer.route,
            "answer_mode": answer.answer_mode, "tables": answer.tables,
            "sql_repaired": answer.sql_repaired, "model": answer.model,
            "cost_usd": answer.cost_usd, "latency_ms": answer.latency_ms,
            "reader": (answer.reader or {}).get("outcome")}
