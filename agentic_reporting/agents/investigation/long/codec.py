"""Tasks and results of an investigation as JSON, so one step can save them and another go on.

``result_from(result_to(r)) == r``: the numbers a later step reads are the ones that were found.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from agentic_reporting.agents.investigation.plan import Cut, ForecastEvidence, Within
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.agents.investigation.wire import WireFinding


def _dump(model: Any) -> dict[str, Any] | None:
    return None if model is None else model.model_dump()


def task_to(task: Task) -> dict[str, Any]:
    out = {field.name: getattr(task, field.name) for field in fields(Task)}
    return {**out, "within": _dump(task.within)}


def task_from(data: dict[str, Any]) -> Task:
    within = data.get("within")
    return Task(**{**data, "within": Within(**within) if within else None})


def _found_to(found: Found) -> dict[str, Any]:
    return {"wire": found.wire.model_dump(), "cut": _dump(found.cut), "evidence": _dump(found.evidence),
            "rows": found.rows, "retryable": found.retryable}


def _found_from(data: dict[str, Any]) -> Found:
    return Found(wire=WireFinding.model_validate(data["wire"]),
                 cut=Cut.model_validate(data["cut"]) if data["cut"] else None,
                 evidence=ForecastEvidence.model_validate(data["evidence"]) if data["evidence"] else None,
                 rows=data["rows"], retryable=data["retryable"])


def result_to(result: Result) -> dict[str, Any]:
    out = {field.name: getattr(result, field.name) for field in fields(Result)}
    return {**out, "found": [_found_to(found) for found in result.found]}


def result_from(data: dict[str, Any]) -> Result:
    return Result(**{**data, "found": [_found_from(found) for found in data["found"]]})
