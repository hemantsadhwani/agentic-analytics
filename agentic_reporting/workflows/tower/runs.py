"""Starting the runs of the tower's state machine. This is all that the web service may do with it.

    runs = Runs(state, machine)
    runs.watch(Watch(month="2013-06", run="r-...", owner="u:asha"))     # opens the cases of a month
    runs.first(case)                                                    # open ... wait_for_person
    start_act_run("C-1a2b3c4d5e")                                       # act, after a person's yes

There is one execution for each run, and the name of an execution can be used once. So a repeated start
starts nothing, whoever repeats it.
"""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass

from agentic_reporting.agents.investigation.long.states import StepFunctions
from agentic_reporting.core.refusals import NotNow
from agentic_reporting.core.store import StateStore, open_from_env
from agentic_reporting.workflows.tower import store
from agentic_reporting.workflows.tower.records import ORG, Case

MACHINE_VARIABLE = "TOWER_STATE_MACHINE_ARN"        # set by Terraform when the tower is on (tower.tf)
AGAIN_SECONDS = 120                                 # a second yes within this time starts nothing


@dataclass(frozen=True)
class Watch:
    """One look at one month. Empty ``month``: the newest closed one. Empty ``run``: a live look."""
    month: str = ""
    run: str = ""
    owner: str = ORG


@dataclass(frozen=True)
class Runs:
    """Starts executions of the one state machine."""
    state: StateStore
    machine: StepFunctions

    def watch(self, look: Watch) -> None:
        """Look at a month of a replay, and open its cases."""
        self.machine.start(look.run, {"go": "watch", **asdict(look)})

    def first(self, case: Case) -> None:
        """Carry a new case to "waiting for a person"."""
        self.machine.start(f"{case.id}-first", {"go": "open", "case": case.id, "owner": case.owner})

    def act(self, case_id: str) -> None:
        """Open the ticket that a person said yes to. ``LookupError`` when there is no such case. A run
        that failed may be started again two minutes later; the case still gets one ticket."""
        owner = store.owner_of(self.state, case_id)
        if owner is None:
            raise LookupError(case_id)
        turn = int(time.time()) // AGAIN_SECONDS
        self.machine.start(f"{case_id}-act-{turn}", {"go": "act", "case": case_id, "owner": owner})


def runs_from_env() -> Runs:
    """The runs of this environment. ``NotNow`` where the tower is off."""
    machine = os.environ.get(MACHINE_VARIABLE)
    if not machine:
        raise NotNow("The control tower is switched off here.")
    return Runs(open_from_env(), StepFunctions(machine))


def start_act_run(case_id: str) -> None:
    """Start the second run of a case. The decision route calls it after the yes is stored."""
    runs_from_env().act(case_id)
