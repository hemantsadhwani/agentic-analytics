"""The product's own numbers, written as log lines CloudWatch turns into metrics (ADR-0037).

    with metrics.answering() as m:          # one question, start to finish
        a = ask(...)
        m.update(route=a.route, status=a.status, cost_usd=a.cost_usd)

One line per answer in CloudWatch's Embedded Metric Format. CloudWatch Logs reads the line and
records four metrics in the namespace ``AR_METRICS_NAMESPACE``, with one dimension,
``Environment`` (``AR_ENV``):

* ``Answers``: 1 per question that reached the chat core;
* ``AnswerErrors``: 1 when the core raised (an answer that says "refused", "not understood"
  or "ask me a clearer question" is the product working, not an error);
* ``AnswerSeconds``: the time the core took;
* ``AnswerCostUsd``: the model cost the answer carries (list-price estimate).

No metrics API call, so no permission beyond writing logs and nothing to flush before the
function freezes. The route, the status and the trace id ride on the same line as plain
fields: a log query can group by them, and they cost nothing as metrics (a dimension per
route would multiply the number of billed metrics by the number of routes).

Off unless ``AR_METRICS_NAMESPACE`` is set (the cloud sets it; a laptop run prints nothing).
A fault here is swallowed: a metric line is never worth an answer.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from agentic_reporting.core import jsonlines

METRICS = (("Answers", "Count"), ("AnswerErrors", "Count"), ("AnswerSeconds", "Seconds"),
           ("AnswerCostUsd", "None"))


def namespace() -> str | None:
    return os.environ.get("AR_METRICS_NAMESPACE") or None


def line(*, seconds: float, error: bool, route: str | None = None, status: str | None = None,
         cost_usd: float = 0.0, **fields: Any) -> dict[str, Any] | None:
    """The log line for one answer, or None when metrics are off."""
    ns = namespace()
    if ns is None:
        return None
    from agentic_reporting.core import tracing
    return {
        "_aws": {"Timestamp": int(time.time() * 1000),
                 "CloudWatchMetrics": [{
                     "Namespace": ns, "Dimensions": [["Environment"]],
                     "Metrics": [{"Name": n, "Unit": u} for n, u in METRICS]}]},
        "Environment": os.environ.get("AR_ENV") or "local",
        "Answers": 1, "AnswerErrors": 1 if error else 0,
        "AnswerSeconds": round(max(0.0, seconds), 3), "AnswerCostUsd": round(float(cost_usd), 7),
        "event": "answer_metrics", "route": route, "status": status,
        "trace_id": tracing.trace_id() or tracing.last_trace_id(), **fields}


def count(name: str) -> None:
    """Count one ``name`` (``ReportFailures``): the same kind of line, with one metric."""
    ns = namespace()
    if ns is None:
        return
    jsonlines.emit({
        "_aws": {"Timestamp": int(time.time() * 1000),
                 "CloudWatchMetrics": [{"Namespace": ns, "Dimensions": [["Environment"]],
                                        "Metrics": [{"Name": name, "Unit": "Count"}]}]},
        "Environment": os.environ.get("AR_ENV") or "local", name: 1, "event": "count"})


@contextmanager
def answering(**fields: Any) -> Iterator[dict[str, Any]]:
    """Time the block as one answer and write its line when it ends. The block fills the
    yielded dict (``route``, ``status``, ``cost_usd``). An exception counts as an error and is
    re-raised unchanged. Afterwards the dict also holds ``trace`` (the answer's trace view, or
    None when tracing is off), ``calls_by_prompt``, ``seconds`` and ``error``."""
    from agentic_reporting.core import tracing
    tracing.last_trace_id(clear=True)       # this thread answered someone else before
    seen: dict[str, Any] = dict(fields)
    t0 = time.perf_counter()
    error = False
    try:
        yield seen
    except BaseException:
        error = True
        raise
    finally:
        seconds = time.perf_counter() - t0
        tid = None
        try:
            rec = line(seconds=seconds, error=error, **seen)
            if rec is not None:
                jsonlines.emit(rec)
            tid = tracing.trace_id() or tracing.last_trace_id()
        except Exception:  # noqa: BLE001, S110 - a metric line is never worth an answer
            pass
        # For the caller, after the line is written (never in it): the answer's own trace as the
        # page draws it (trace_view.py), its time and whether it failed (ops.py records them).
        try:
            from agentic_reporting.core import trace_view
            spans = tracing.take(tid)
            seen["calls_by_prompt"] = trace_view.calls_by_prompt(spans)
            seen["trace"] = trace_view.view(spans)
        except Exception:  # noqa: BLE001 - nor is a trace view
            seen["trace"] = None
        seen["seconds"], seen["error"] = round(seconds, 3), error
