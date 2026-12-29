"""The Lambda behind every step of the tower's state machine (``aref-<env>-tower``, ``tower.tf``).

It runs from the chat's own package, so a step has the same database, models, documents and forecasts as
the chat. One warm worker may serve many cases: nothing of a case stays in it.

All steps of a case run under one trace id, the one the case holds. Each call joins that trace as a caller
would, with the standard ``traceparent`` text.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import replace
from typing import Any

from agentic_reporting.core import jsonlines, tracing
from agentic_reporting.workflows.tower import numbers, opening, steps, store
from agentic_reporting.workflows.tower.bench import Bench

_BENCH: Bench | None = None


def _bench() -> Bench:
    """The worker's bench. The forecasts are asked for each time: a new store may have come."""
    global _BENCH
    from agentic_reporting.api import cloud_api
    from agentic_reporting.workflows.tower.wiring import bench_from_env, forecast_file
    app = cloud_api._app()
    if _BENCH is None:
        _BENCH = bench_from_env(app)
    investigator = replace(_BENCH.investigator, forecasts=app.current_forecasts())
    return replace(_BENCH, investigator=investigator, forecasts=forecast_file(app))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """One step. An error is raised again: Step Functions reads its class name and tries again."""
    began, error = time.perf_counter(), ""
    try:
        return work(_bench(), event)
    except Exception as problem:
        error = type(problem).__name__
        raise
    finally:
        jsonlines.emit({"event": "tower_step", "step": event["step"], "case": event.get("case"),
                        "run": event.get("run"), "error": error or None,
                        "ms": int((time.perf_counter() - began) * 1000)})
        tracing.flush()


def work(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """What ``event`` asks for: a look at a month, a step of a case, or the end of a case that failed."""
    if event["step"] == "watch":
        return opening.open_cases(bench, event)
    do = steps.fail_step if event["step"] == "failed" else steps.run_step
    with numbers.counted(bench, event), tracing.remote(_parent(bench, event)), tracing.trace(
            "control-tower", as_type="chain", tags=["tower", event["step"]],
            metadata={"case": event["case"], "step": event["step"]}):
        return do(bench, event)


def _parent(bench: Bench, event: dict[str, Any]) -> str | None:
    """The case's trace as a ``traceparent``: version, trace id, a new parent id, "sampled"."""
    case = store.read(bench.state, event["owner"], event["case"])
    return f"00-{case.trace_id}-{secrets.token_hex(8)}-01" if case else None
