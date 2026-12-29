"""The improvement team's side on AWS: the Lambda behind the state machine ``aref-<env>-improve``.

    {"step": "collect", "run": "<id>"}    read the feedback files, group the failures, write the groups
    {"step": "diagnose", "run": "<id>"}   one agent for each group; write one file for each diagnosis

It reads the feedback files and the Operations records. It writes only below ``improvement/`` in S3 and
has no way to reach the repository. What the other side reads is ``improvement/diagnoses/<run>/<group>.json``.
A step that runs twice writes over its own files, so no group is counted twice.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, date, datetime
from typing import Any

from agentic_reporting.agents.improvement.ask import GEMMA
from agentic_reporting.agents.improvement.collect import collect
from agentic_reporting.agents.improvement.diagnose import Evidence, Stamp, diagnose
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.group import group, name_group
from agentic_reporting.agents.improvement.records import Group
from agentic_reporting.core import jsonlines, tracing
from agentic_reporting.core.blobs import BlobStore, open_blobs
from agentic_reporting.core.day_budget import budget_from_env
from agentic_reporting.core.release_record import current_release

GROUPS = "improvement/groups"
DIAGNOSES = "improvement/diagnoses"
JSON = "application/json"
RUN = re.compile(r"[A-Za-z0-9-]{1,64}")      # a run id becomes part of a file name


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """One step of one run. An error is raised again: Step Functions tries the step once more."""
    step, run = event["step"], event["run"]
    if not RUN.fullmatch(run):
        raise ValueError("a run id holds letters, digits and hyphens only, at most 64")
    blobs = open_blobs(os.environ["IMPROVEMENT_STORE"])
    try:
        with tracing.trace("improvement", tags=["improvement", step], metadata={"run": run}):
            done = collect_step(run, blobs) if step == "collect" else diagnose_step(run, blobs)
        jsonlines.emit({"event": "improvement_step", "run": run, "step": step, **done})
        return {"run": run, **done}
    finally:
        tracing.flush()


def collect_step(run: str, blobs: BlobStore, today: date | None = None) -> dict[str, Any]:
    """Write the groups of the last week's failures. ``go`` says if there is anything to diagnose."""
    found = collect(blobs, today or datetime.now(UTC).date())
    groups = group(found.failures)
    text = json.dumps([one.model_dump(mode="json") for one in groups])
    blobs.put(f"{GROUPS}/{run}.json", text.encode("utf-8"), JSON)
    return {"go": "diagnose" if groups else "stop", "failures": len(found.failures),
            "unreadable": found.unreadable, "groups": len(groups)}


def diagnose_step(run: str, blobs: BlobStore, store: Any = None, model: Any = None) -> dict[str, Any]:
    """Write one file for each group that got a diagnosis, unless the day's model budget is used up."""
    budget = budget_from_env()
    if not budget.under_cap():
        return {"diagnoses": 0, "stopped": "the day's model budget is used up"}
    model = Spending(model or _gemma(), budget)
    held = json.loads(blobs.get(f"{GROUPS}/{run}.json") or b"[]")
    groups = [name_group(model, Group.model_validate(one)) for one in held]
    stamp = Stamp(datetime.now(UTC), current_release())
    diagnoses = diagnose(groups, Evidence(Desk(), store or _state_table()), model, stamp)
    for found in diagnoses:
        blobs.put(f"{DIAGNOSES}/{run}/{found.group.id}.json", found.model_dump_json().encode("utf-8"), JSON)
    return {"diagnoses": len(diagnoses), "without_diagnosis": len(groups) - len(diagnoses)}


class Spending:
    """A model whose cost is added to the day's one budget after each call."""

    def __init__(self, model: Any, budget: Any) -> None:
        self.inner, self.budget, self.model = model, budget, model.model

    def complete(self, **call: Any) -> Any:
        """The wrapped model's answer."""
        answer = self.inner.complete(**call)
        self.budget.spend(answer.cost_usd)
        return answer


def _gemma() -> Any:
    from agentic_reporting.core.providers import get_provider
    return get_provider("bedrock-converse", GEMMA)


def _state_table() -> Any:
    from agentic_reporting.core.store.dynamodb import DynamoStore
    return DynamoStore(os.environ["STATE_TABLE"])
