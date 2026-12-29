"""The steps of a case. Two short runs of the state machine do them; nothing waits inside AWS.

    first run    open > investigate > review > propose > rules > wait_for_person
    second run   act > close                     (a person's yes starts it)

The watcher writes the case, then starts its first run. ``STEPS`` names the function behind each step.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_reporting.workflows.tower.records import Case, Step

FIRST_RUN: tuple[Step, ...] = ("open", "investigate", "review", "propose", "rules", "wait_for_person")
SECOND_RUN: tuple[Step, ...] = ("act", "close")


def open_step(case: Case) -> Case:
    """Check that the case may run: the product is on, and the day's caps are not used up."""
    raise NotImplementedError("built by stream BE1")


def investigate_step(case: Case) -> Case:
    """Let the investigation team explain the change; keeps ``finding``."""
    raise NotImplementedError("built by stream BE1")


def review_step(case: Case) -> Case:
    """Ask the demand agent over A2A to review the forecast; keeps ``review``."""
    raise NotImplementedError("built by stream BE1")


def propose_step(case: Case) -> Case:
    """Draft the ticket (``agents/action/propose.py``), or close the case as ``no_action``."""
    raise NotImplementedError("built by stream BE1")


def rules_step(case: Case) -> Case:
    """Check the ticket (``agents/action/rules.py``), or close the case as ``refused_by_rules``."""
    raise NotImplementedError("built by stream BE1")


def wait_step(case: Case) -> Case:
    """Mark the case as waiting for a person, and close the ones it replaces. The first run ends."""
    raise NotImplementedError("built by stream BE1")


def act_step(case: Case) -> Case:
    """Open the ticket the person said yes to (``agents/action/act.py``)."""
    raise NotImplementedError("built by stream BE1")


def close_step(case: Case) -> Case:
    """Close the case and say how it ended. The second run ends."""
    raise NotImplementedError("built by stream BE1")


STEPS: dict[Step, Callable[[Case], Case]] = {
    "open": open_step, "investigate": investigate_step, "review": review_step, "propose": propose_step,
    "rules": rules_step, "wait_for_person": wait_step, "act": act_step, "close": close_step}


def run_step(event: dict[str, Any]) -> dict[str, Any]:
    """Do one step: read the case, call its function in ``STEPS``, save the case. ``event`` holds the step,
    the case id and the owner; the reply holds the ids and the word the state machine chooses by."""
    raise NotImplementedError("built by stream BE1")
