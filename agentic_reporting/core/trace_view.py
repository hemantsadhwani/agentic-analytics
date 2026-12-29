"""One answer's trace as the page draws it (ADR-0037): span lines in, a ``trace`` block out.

The spans come from this process's own memory (``tracing.take``), never from AWS. Only an
allow-list of fields leaves: names, kinds, times, model, tokens, cost, an agent task's id and
state, and an error's TYPE. Never a question, an answer, a prompt, a user id or an error's
message, even when ``AR_TRACE_CONTENT=1`` put text into the spans.
"""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.core.providers.model_names import shown_name
from agentic_reporting.core.stamps import AGENT_NAME, PROMPT_HASH, PROMPT_NAME

MAX_SPANS = 300
_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,60}$")
_KIND = {"invoke_agent": "agent", "execute_tool": "tool", "chat": "model"}


def _kind(attrs: dict[str, Any]) -> str:
    op = attrs.get("gen_ai.operation.name")
    if op in _KIND:
        return _KIND[op]
    return "guardrail" if attrs.get("aref.kind") == "guardrail" else "step"


def _error(span: dict[str, Any]) -> str | None:
    if span.get("status") != "ERROR":
        return None
    t = (span.get("attributes") or {}).get("error.type")
    if isinstance(t, str) and _TYPE.match(t):
        return t
    head = str(span.get("status_message") or "").split(":", 1)[0].strip()
    return head if _TYPE.match(head) else "error"


def _detail(attrs: dict[str, Any]) -> str | None:
    bits = [str(attrs[k]) for k in ("aref.task", "aref.status", "aref.plan_source", "aref.verdict")
            if isinstance(attrs.get(k), str | int) and _TYPE.match(str(attrs[k]))]
    return " · ".join(bits) or None


def _model(attrs: dict[str, Any]) -> str | None:
    model = attrs.get("gen_ai.request.model") or attrs.get("gen_ai.response.model")
    return shown_name(str(model))[:80] if model else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _children(spans: list[dict[str, Any]]) -> dict[Any, list[dict[str, Any]]]:
    """Each span's children in start order, by parent span id; None holds the roots (a span
    whose parent is not among these spans is a root)."""
    by_id = {s.get("span_id"): s for s in spans}
    kids: dict[Any, list[dict[str, Any]]] = {}
    for s in spans:
        parent = s.get("parent_span_id")
        kids.setdefault(parent if parent in by_id else None, []).append(s)
    for group in kids.values():
        group.sort(key=lambda s: s.get("start_ns") or 0)
    return kids


def _walk(span: dict[str, Any], depth: int, kids: dict[Any, list[dict[str, Any]]],
          order: list[tuple[dict[str, Any], int]]) -> None:
    """Append the span and, depth first, its children to ``order`` with their depths."""
    order.append((span, depth))
    for child in kids.get(span.get("span_id"), []):
        _walk(child, depth + 1, kids, order)


def _row(span: dict[str, Any], depth: int, t0: int) -> dict[str, Any]:
    """One span as the page's row: the allow-listed fields only, model fields for a model call."""
    a = span.get("attributes") or {}
    kind = _kind(a)
    row: dict[str, Any] = {"name": shown_name(str(span.get("name") or ""))[:80], "kind": kind,
                           "depth": depth,
                           "start_ms": round(((span.get("start_ns") or t0) - t0) / 1e6, 1),
                           "ms": round(float(span.get("ms") or 0), 1)}
    if (err := _error(span)) is not None:
        row["error"] = err
    if kind == "model":
        row["model"] = _model(a)
        row["tokens_in"] = _int(a.get("gen_ai.usage.input_tokens"))
        row["tokens_out"] = _int(a.get("gen_ai.usage.output_tokens"))
        c = a.get("aref.cost_usd")
        row["cost_usd"] = round(float(c), 7) if isinstance(c, int | float) else None
    if (detail := _detail(a)) is not None:
        row["detail"] = detail
    return row


def calls_by_prompt(spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The model calls among ``spans``, counted by the agent, the prompt and the model that made them
    (``stamps.py``). Kept with the answer's Operations record, so the page can filter by agent."""
    counted: dict[tuple[Any, ...], dict[str, Any]] = {}
    for span in spans:
        attributes = span.get("attributes") or {}
        if _kind(attributes) != "model":
            continue
        stamp = (attributes.get(AGENT_NAME), attributes.get(PROMPT_NAME), attributes.get(PROMPT_HASH),
                 _model(attributes))
        row = counted.setdefault(stamp, {"agent": stamp[0], "prompt": stamp[1], "hash": stamp[2],
                                         "model": stamp[3], "calls": 0, "cost_usd": 0.0})
        row["calls"] += 1
        row["cost_usd"] = round(row["cost_usd"] + float(attributes.get("aref.cost_usd") or 0), 7)
    return list(counted.values())


def view(spans: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The ``trace`` block (``Trace`` in ``blocks/contract.py``, without its type) for the spans of ONE
    trace, or None when there are none. Depth-first, children in start order; the first root is the
    answer itself, and times count from its start."""
    if not spans:
        return None
    kids = _children(spans)
    roots = kids.get(None, [])
    t0 = min((s.get("start_ns") or 0) for s in spans)
    end = max((s.get("start_ns") or 0) + float(s.get("ms") or 0) * 1e6 for s in spans)
    order: list[tuple[dict[str, Any], int]] = []
    for root in roots:
        _walk(root, 0, kids, order)
    out = [_row(span, depth, t0) for span, depth in order]
    calls = tokens_in = tokens_out = 0
    cost = 0.0
    for row in out:
        if row["kind"] == "model":
            calls += 1
            tokens_in += row["tokens_in"] or 0
            tokens_out += row["tokens_out"] or 0
            cost += row["cost_usd"] or 0.0
    root = roots[0] if roots else spans[0]
    return {"trace_id": str(root.get("trace_id") or ""),
            "total_ms": round(max(float(root.get("ms") or 0), (end - t0) / 1e6), 1),
            "cost_usd": round(cost, 7), "model_calls": calls,
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "spans": out[:MAX_SPANS], "truncated": max(0, len(out) - MAX_SPANS)}
