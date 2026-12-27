"""The pipeline's one Lambda function: one step per call. The state machine picks the step.

    {"step": "land" | "plan" | "silver" | "gold" | "balance" | "publish" | "catalogue", "state": {...}}
    {"step": "fail", "state": {...}, "error": "...", "cause": "..."}
    {"step": "decide", "target": "<file id or version>", "decision": "withdrawn" | "accepted", "reason": ""}
    {"step": "roll_back", "version": "v0123..."}        a person puts an earlier version back
    {"check": "imports"}                                load everything, touch nothing

Environment (``infra/modules/app/sales.tf``): ``SALES_BUCKET`` and ``SALES_ENVIRONMENT`` (aref-dev).
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from agentic_reporting import jsonlines
from sales_pipeline import publish, raw
from sales_pipeline.catalogue import Catalogue
from sales_pipeline.contract import load_contract
from sales_pipeline.run import new_run
from sales_pipeline.steps import STEPS, Settings, State, fail
from sales_pipeline.steps import catalogue as follow_live
from sales_pipeline.storage import open_store


@lru_cache(maxsize=1)
def _settings_from_env() -> Settings:
    import boto3
    url = f"s3://{os.environ['SALES_BUCKET']}"
    catalogue = Catalogue(boto3.client("glue"), os.environ["SALES_ENVIRONMENT"], url)
    return Settings(open_store(url), load_contract(), catalogue)


def _by_a_person(settings: Settings, event: dict[str, Any]) -> State:
    """The two steps no schedule starts."""
    if event["step"] == "decide":
        return raw.decide(settings.store, event["target"], event["decision"], reason=event.get("reason", ""))
    state = new_run()
    live = publish.roll_back(settings.store, event["version"], state["started_at"], state["run_id"])
    return follow_live(settings, {**state, "version": live.version})


def _run_step(settings: Settings, event: dict[str, Any]) -> State:
    step, state = event["step"], event.get("state") or {}
    if step in STEPS:
        return STEPS[step](settings, state)
    if step == "fail":
        return fail(settings, state, f"{event.get('error', '')}: {event.get('cause', '')}")
    if step in ("decide", "roll_back"):
        return _by_a_person(settings, event)
    raise ValueError(f"unknown step {step!r}")


def handler(event: dict[str, Any], context: Any = None, *, settings: Settings | None = None) -> State:
    """Do one step and return the new state."""
    if event.get("check") == "imports":     # this module has already loaded everything a step needs
        return {"ok": True, "check": "imports", "tables": len(load_contract().gold_columns())}
    out = _run_step(settings or _settings_from_env(), event)
    jsonlines.emit({"event": "sales_pipeline", "step": event["step"], "status": out.get("status"),
                    "run_id": out.get("run_id"), "version": out.get("version"),
                    "refused_files": out.get("refused_files", []), "message": out.get("message", "")})
    return out
