"""One whole run on a folder, step by step, in the order of ``steps.NEXT`` (the state machine's order)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from agentic_reporting.core import jsonlines
from sales_pipeline.steps import ENDS, NEXT, STEPS, Settings, State


def new_run() -> State:
    """The state a run starts with. On AWS the state machine gives both values."""
    now = datetime.now(UTC)
    return {"run_id": f"{now:%Y%m%dT%H%M%S}-{uuid4().hex[:6]}",
            "started_at": now.isoformat(timespec="milliseconds")}


def run(settings: Settings, state: State | None = None, start: str = "land") -> State:
    """Do every step until the run ends. Raises what a step raises: the run then died there."""
    state = state or new_run()
    step: str | None = start
    while step:
        state = STEPS[step](settings, state)
        jsonlines.emit({"event": "sales_pipeline", "step": step, "status": state["status"],
                        "run_id": state["run_id"], "version": state.get("version")})
        step = NEXT[step].get(state["status"])
    return state


def ended_well(state: State) -> bool:
    return ENDS.get(state["status"], False)
