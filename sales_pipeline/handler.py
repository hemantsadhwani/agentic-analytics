"""The pipeline's one Lambda function: one step per call. The state machine picks the step.

    {"step": "land" | "plan" | "silver" | "gold" | "balance" | "publish" | "refresh", "state": {...}}
    {"step": "fail", "state": {...}, "error": "...", "cause": "..."}
    {"step": "decide", "target": "<file id or version>", "decision": "...", "reason": ""}
                                                        withdrawn, accepted or undecided
    {"step": "roll_back", "version": "v0123..."}        a person puts an earlier version back; the files
                                                        that made the live one different are withdrawn
    {"check": "imports"}                                load everything, touch nothing

Environment (``infra/modules/app/sales.tf``): ``SALES_BUCKET``.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from agentic_reporting import jsonlines
from sales_pipeline import publish, raw
from sales_pipeline.contract import load_contract
from sales_pipeline.run import new_run
from sales_pipeline.steps import STEPS, Settings, State, fail, refresh
from sales_pipeline.storage import open_store


@lru_cache(maxsize=1)
def _settings_from_env() -> Settings:
    return Settings(open_store(f"s3://{os.environ['SALES_BUCKET']}"), load_contract())


def _by_a_person(settings: Settings, event: dict[str, Any]) -> State:
    """The two steps no schedule starts."""
    if event["step"] == "decide":
        return raw.decide(settings.store, event["target"], event["decision"], event.get("reason", ""))
    state = new_run()
    live = publish.roll_back(settings.store, event["version"], state["started_at"], state["run_id"])
    return refresh(settings, {**state, "version": live.version})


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
