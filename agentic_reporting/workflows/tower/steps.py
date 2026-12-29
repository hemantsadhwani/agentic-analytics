"""The steps of a case. Two short runs of the state machine do them; nothing waits inside AWS.

    first run    open > investigate > review > propose > rules > wait_for_person
    second run   act                         (a person's yes starts it; opening the ticket closes the case)

``run_step`` does one step in one Lambda call. A step may run twice: its worker died, or AWS tried again.
That loses nothing and pays nothing twice:

* the case is stored before and after each step, and it only goes forward (``store.save``);
* what the models made is kept in the ledger under the step's name, with its dollars;
* a review and a ticket have ids of their own, so asking again gets the same one.

A case that somebody closed in the meantime ends its run at the next step.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.action.act import act
from agentic_reporting.agents.action.propose import propose
from agentic_reporting.agents.action.rules import check_rules
from agentic_reporting.agents.investigation.long.ledger import Done
from agentic_reporting.core.refusals import LimitReached
from agentic_reporting.workflows.tower import caps, store
from agentic_reporting.workflows.tower.bench import Bench, Counted
from agentic_reporting.workflows.tower.board import Result, Worklog, specialists_of
from agentic_reporting.workflows.tower.investigate import find
from agentic_reporting.workflows.tower.records import (
    PATHS,
    Case,
    Finding,
    ProposedAction,
    Step,
    replaced_by,
)
from agentic_reporting.workflows.tower.review import ask

FIRST_RUN: tuple[Step, ...] = ("open", "investigate", "review", "propose", "rules", "wait_for_person")
SECOND_RUN: tuple[Step, ...] = ("act",)
END = "end"                             # the word that ends a run of the state machine
NOT_OPENED = "The ticket could not be opened yet. The yes is kept: send it again in two minutes."


@dataclass(frozen=True)
class Did:
    """What a step leaves: the case as it is now, and the step's row on the board."""
    case: Case
    row: Result


def open_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Check that the case may run: the product is on, and the day's caps are not used up. A case that may
    not closes as ``stopped_by_limit``, and the row says which limit it was."""
    try:
        caps.check_on(bench.paused)
        caps.check_day(bench.state, case.owner, bench.ledger.budget)
    except LimitReached as reached:
        return Did(case.changed(status="close", closed_as="stopped_by_limit"), Result(str(reached)))
    return Did(case, Result("The case may run."))


def investigate_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Let the investigation team explain the change; keeps ``finding``."""
    done = bench.ledger.once(case, "investigate", lambda: find(bench.investigator, case, specialists_of(log)))
    finding = Finding.model_validate(done.out["finding"])
    return Did(case.changed(finding=finding), Result(finding.sentences[0], cost_usd=done.usd))


def review_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Ask the demand agent over A2A to review the forecast; keeps ``review``. Without an answer the case
    goes on without one, and the row says so."""
    answer = ask(bench.reviews, case, bench.sleep)
    return Did(case.changed(review=answer.review) if answer.review else case,
               Result(answer.said, cost_usd=answer.cost_usd))


def propose_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Draft the ticket (``agents/action/propose.py``), or close the case as ``no_action``."""
    done = bench.ledger.once(case, "propose", lambda: _draft(bench, case))
    if done.out["action"] is None:
        return Did(case.changed(status="close", closed_as="no_action"),
                   Result("No ticket fits: the miss does not sit in one part."))
    action = ProposedAction.model_validate(done.out["action"])
    return Did(case.changed(action=action), Result(f"One ticket for {action.owner}.", cost_usd=done.usd))


def _draft(bench: Bench, case: Case) -> Done:
    writer = Counted(bench.writer)
    drafted = propose(case, writer)
    action = drafted.action.model_dump(mode="json") if drafted.action else None
    return Done({"action": action}, writer.spent.spent_usd, writer.spent.llm_calls)


def rules_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Check the ticket (``agents/action/rules.py``), or close the case as ``refused_by_rules``."""
    results = check_rules(case, bench.tickets_today())
    broken = [result for result in results if not result.passed]
    if broken:
        return Did(case.changed(rules=results, status="close", closed_as="refused_by_rules"),
                   Result(broken[0].reason))
    return Did(case.changed(rules=results), Result(f"{len(results)} of {len(results)} rules passed."))


def act_step(bench: Bench, case: Case, log: Worklog) -> Did:
    """Open the ticket the person said yes to (``agents/action/act.py``). That closes the case."""
    try:
        done = act(case, bench.tickets)
    except Exception:
        log.end("act", Result(NOT_OPENED, state="failed"))
        raise
    return Did(done, Result(f"Ticket {done.ticket.id} is open."))


STEPS: dict[Step, Callable[[Bench, Case, Worklog], Did]] = {
    "open": open_step, "investigate": investigate_step, "review": review_step, "propose": propose_step,
    "rules": rules_step, "act": act_step}


def run_step(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """Do one step: read the case, call its function in ``STEPS``, save the case. ``event`` holds the step,
    the case id and the owner; the reply holds the ids and the word the state machine chooses by. A run of
    ``act`` without a person's yes ends at once, and the case goes on waiting."""
    step = event["step"]
    case = store.read(bench.state, event["owner"], event["case"])
    if case is None or case.status == "close" or (step == "act" and not case.said_yes):
        return _reply(event, END)
    path = PATHS[case.kind]
    if path.index(case.status) <= path.index(step):
        case = _do(bench, case, step)
    return _reply(event, END if case.status == "close" else _after(case, step))


def _do(bench: Bench, case: Case, step: Step) -> Case:
    """The case after ``step``. When somebody moved it further meanwhile, the case as they left it."""
    if case.status != step:
        case = _keep(bench, case.changed(status=step))
        if case.status != step:
            return case
    log = Worklog(bench.state, case)
    log.begin(step)
    if step == "wait_for_person":
        _replace_older(bench, case)
        return case
    did = STEPS[step](bench, case, log)
    log.end(step, did.row)
    return _keep(bench, did.case)


def _keep(bench: Bench, case: Case) -> Case:
    """Store ``case``. The stored one is returned when it is as far already."""
    if store.save(bench.state, case):
        return case
    return store.read(bench.state, case.owner, case.id) or case


def _replace_older(bench: Bench, case: Case) -> None:
    """Close the owner's undecided cases of earlier replays, now that a newer one waits."""
    for older in replaced_by(case, store.cases_of(bench.state, case.owner)):
        store.save(bench.state, older.changed(status="close", closed_as="not_decided"))


def _after(case: Case, step: Step) -> str:
    """The next step of this run, or the word that ends it."""
    if step in ("wait_for_person", "act"):
        return END
    path = PATHS[case.kind]
    return path[path.index(step) + 1]


def _reply(event: dict[str, Any], go: str) -> dict[str, Any]:
    return {"go": go, "case": event["case"], "owner": event["owner"]}


def fail_step(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """A step failed after all its retries: say on the board where it stopped, and close the case. A case
    with a person's yes stays open: the approver can send the yes again, and the ticket is tried again."""
    case = store.read(bench.state, event["owner"], event["case"])
    if case is not None and case.status != "close":
        Worklog(bench.state, case).fail_running()
        if not case.said_yes:
            store.save(bench.state, case.changed(status="close", closed_as="failed"))
    return _reply(event, END)
