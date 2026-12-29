"""The Lambda behind every step of the state machine (``aref-<env>-long``).

It runs from the chat's own package, so a step has the same database, models, documents and
forecasts as the chat. One warm worker may serve many jobs: nothing of a job stays in it.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

from agentic_reporting.agents.investigation.long.bench import Bench
from agentic_reporting.agents.investigation.long.steps import run_step
from agentic_reporting.core import jsonlines, tracing

_BENCH: Bench | None = None


def _bench() -> Bench:
    """The worker's bench. The forecasts are asked for each time: a new store may have come."""
    global _BENCH
    from agentic_reporting.api import cloud_api
    app = cloud_api._app()
    if _BENCH is None:
        from agentic_reporting.agents.investigation.long.wiring import bench_from_env
        _BENCH = bench_from_env(app)
    investigator = replace(_BENCH.investigator, docs=app.docs, forecasts=app.current_forecasts())
    return replace(_BENCH, investigator=investigator)


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """One step. An error is raised again: Step Functions reads its class name and tries again."""
    began, out, error = time.perf_counter(), {}, ""
    try:
        with tracing.trace("long-investigation", tags=["long", event["step"]],
                           metadata={"job": event["job"], "round": event.get("round", 0)}):
            out = run_step(_bench(), event)
        return out
    except Exception as e:
        error = type(e).__name__
        raise
    finally:
        jsonlines.emit({"event": "long_step", "job": event["job"], "step": event["step"],
                        "round": event.get("round", 0), "task": event.get("task"), "go": out.get("go"),
                        "error": error or None, "ms": int((time.perf_counter() - began) * 1000)})
        tracing.flush()
