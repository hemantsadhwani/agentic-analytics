"""``ask``: one question to one checked answer. The guards first, then the routes, then the audit line."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.request import AskOptions
from agentic_reporting.agents.sales_chat.chat.routing import _ask
from agentic_reporting.agents.sales_chat.chat_audit import _Audit
from agentic_reporting.agents.sales_chat.timeframe import (
    fix_spelling,
)
from agentic_reporting.core import guardrail, tracing
from agentic_reporting.core.prompt_guard import strip_orders


def ask(question: str, db: str | Path, sql_provider: Any, answer_provider: Any = None, *,
        options: AskOptions | None = None) -> ChatAnswer:
    """One question to a checked answer. ``answer_provider`` writes the prose (default: the
    SQL provider). ``options``: the metric chosen, the audit log and the optional routes
    (``AskOptions``; None = none of them)."""
    options = options or AskOptions()
    t0 = time.perf_counter()
    with tracing.trace("sales-assistant", tags=["chat"],
                       input={"question": question, "metric": options.metric}
                       ) as tr:
        asked = question
        # An order to the assistant inside the message is dropped before any model reads it;
        # a message that is only an order is refused (prompt_guard; ADR-0034). Then the managed
        # guardrail, when one is configured (guardrail.py; off by default).
        question, orders = strip_orders(question)
        refusal = None
        if orders and not question:
            refusal = {"ok": False, "guard": "prompt_order", "orders": orders}
        elif (g := guardrail.get()) is not None:
            v = g.check_input(question)
            if v.blocked:
                refusal = {"ok": False, "guard": "bedrock_guardrail", "guardrail": v.to_dict()}
        if refusal is not None:
            out = ChatAnswer("refused", asked, "That reads as an instruction to the assistant, "
                             "not a question about the data or the documents. Ask about sales, "
                             "products, forecasts or the documents.", check=refusal)
            out.latency_ms = int((time.perf_counter() - t0) * 1000)
            _Audit(options.audit).write(out, options.audit_extra)
            tr.update(output={"text": out.text}, metadata={"status": out.status,
                                                           "guard": refusal["guard"]})
            tr.score_trace(name="answered", value=0)
            return out
        asked_clean = question
        question, fixes = fix_spelling(question)      # "this quater" -> "this quarter", shown
        out = _ask(question, db, sql_provider, answer_provider or sql_provider, options)
        if orders:
            out.assumptions = [f"ignored an instruction to the assistant in the message: "
                               f"'{o}'" for o in orders] + out.assumptions
        if fixes:
            out.assumptions = [f"spelling: read '{asked_clean}' as '{question}' ("
                               + ", ".join(f"'{a}' as '{b}'" for a, b in fixes) + ")"
                               ] + out.assumptions
        out.latency_ms = int((time.perf_counter() - t0) * 1000)
        _Audit(options.audit).write(out, options.audit_extra)
        tr.update(output={"text": out.text, "sql": out.sql or out.cypher},
                  metadata={"status": out.status, "route": out.route,
                            "answer_mode": out.answer_mode, "tables": out.tables,
                            "sql_repaired": out.sql_repaired, "model": out.model,
                            "cost_usd": out.cost_usd, "latency_ms": out.latency_ms,
                            "reader": (out.reader or {}).get("outcome")})
        tr.score_trace(name="answered", value=1 if out.status == "answered" else 0)
    return out
