"""The sales analyst: splits the change into parts. A model may pick the splits; code runs them."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation import code_first
from agentic_reporting.agents.investigation import cuts as cutmod
from agentic_reporting.agents.investigation.agents.cut_report import cut_finding
from agentic_reporting.agents.investigation.agents.sales_picks import _within_scope, pick_cuts, pick_drills
from agentic_reporting.agents.investigation.dims import allowed, by_name
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.core import progress

MINIMUM_WAIT_S = 5.0         # how long the analyst's drill-down waits for round 1's minimum


def cut_key(name: str, within: Within | None) -> tuple[str, str, str | None, str | None]:
    """A cut's identity in one run: the dimension and inside which member (the scope's filters
    are the run's own, the same for every task)."""
    return ("cut", name, within.dimension if within else None, within.member if within else None)


def sales(run: Run, task: Task) -> Result:
    """Split the change into parts, and look inside the parts that stand out."""
    if task.id != run.minimum_task:
        return _sales(run, task)
    try:                                       # round 1's minimum: its findings, then the event
        res = code_first.keep_what_stands_out(run, _sales(run, task))
        run.minimum_found = list(res.found)
        return res
    finally:
        run.minimum_done.set()


def _round1_found(run: Run, task: Task, found: list[Found]) -> list[Found]:
    """The round-1 cuts a drill-down may choose from: this task's own and the minimum's (the
    standard splits), waiting at most ``MINIMUM_WAIT_S`` for the minimum's task to end."""
    if not run.minimum_task or task.id == run.minimum_task or task.round != 1:
        return found
    run.minimum_done.wait(MINIMUM_WAIT_S)
    return [*run.minimum_found, *found]


def _sales(run: Run, task: Task) -> Result:
    try:
        scope = _within_scope(run, task.within)
    except Exception as e:  # noqa: BLE001
        return Result(task.id, "failed", note=f"cannot split inside {task.within}: {e}")
    options = _offered_cuts(run, task, scope)
    if not options:
        return Result(task.id, "failed", note="no cut can split this scope")
    picks, source = _choose_cuts(run, task, options)
    if task.cuts and not picks:
        return Result(task.id, "failed", note=f"the preset cuts {task.cuts} cannot split this scope")
    if source == "standard":
        run.board.step(task, "standard cuts (the model's picks failed)" if picks else
                       "no added splits (the model's picks failed; the standard splits stand)")
    found: list[Found] = []
    repeats = _run_cuts(run, task, [*_named_cuts(run, task, options), *picks], found)
    if task.within is None and not task.cuts and run.caps.drills_per_task:
        repeats += _run_drills(run, task, found)
    return _sales_result(run, task, found, repeats)


def _offered_cuts(run: Run, task: Task, scope: Any) -> list[str]:
    """The cuts that can split the task's scope; on a retry, without the ones that failed."""
    options = allowed(scope, run.db)
    if task.problems:                         # a retry: the failed cuts are not offered again
        failed = {f.cut.dimension for f in run.board.found.get(task.id, []) if f.cut
                  and f.wire.status in ("failed", "unchecked")}
        options = [c for c in options if c not in failed] or options
    return options


def _named_cuts(run: Run, task: Task, options: list[str]) -> list[str]:
    """The splits the question names: round 1's minimum runs them (preset), else the analyst."""
    named = run.named_cuts if task.round == 1 and not run.minimum_task else []
    return [c for c in [*named, *task.require] if c in options]


def _choose_cuts(run: Run, task: Task, options: list[str]) -> tuple[list[str], str]:
    """``(cuts, source)``: a playbook rule's preset cuts (no model pick), else the analyst's."""
    if task.cuts:
        return [c for c in task.cuts if c in options], "preset"
    return pick_cuts(run, task, options)


def _measure(run: Run, task: Task, name: str, within: Within | None) -> Found | None:
    """Claim the cut for this task and run it (SQL by code); None when another task of the run
    already measured it."""
    if not run.claim(cut_key(name, within), task.id):
        return None
    run.board.step(task, f"by {by_name(name).label}"
                   + (f", inside {within.member}" if within else ""))
    with progress.stage("run_cut"), progress.reporting(None):    # SQL compiled by code
        cut = cutmod.run_cut(run.scope, name, run.periods, run.db,
                             cutmod.CutOptions(within=within))
    return cut_finding(run, task, cut)


def _run_cuts(run: Run, task: Task, names: list[str], found: list[Found]) -> int:
    """Run ``names`` in order into ``found``, up to the cap and while the task is open (a name
    already measured: the next one). Returns how many were already measured."""
    repeats = 0
    cap = max(run.caps.cuts_per_task, len(task.cuts))     # a preset list runs whole
    for name in dict.fromkeys(names):
        if len(found) >= cap or task.id in run.board.closed:
            break
        f = _measure(run, task, name, task.within)
        if f is None:
            repeats += 1
            continue
        found.append(f)
    return repeats


def _run_drills(run: Run, task: Task, found: list[Found]) -> int:
    """The drill-downs the analyst picks from round 1's cuts, run into ``found`` while the task
    is open. Returns how many were already measured."""
    repeats = 0
    drills, _ = pick_drills(run, task, _round1_found(run, task, found))
    for w, name in drills:
        if task.id in run.board.closed:   # its time is up: claim nothing more
            break
        f = _measure(run, task, name, w)
        if f is None:
            repeats += 1
            continue
        found.append(f)
    return repeats


def _sales_result(run: Run, task: Task, found: list[Found], repeats: int) -> Result:
    """The task's result: done with its cuts, or skipped when it added nothing new."""
    if not found and repeats:
        return Result(task.id, "skipped", note="Already measured in round 1."
                      if task.round > 1 else "Already measured by another task.",
                      record={"repeats": repeats})
    if not found and run.minimum_task and task.round == 1 and task.id != run.minimum_task:
        return Result(task.id, "skipped", note="Added nothing to the standard splits.")
    return Result(task.id, "done", found=found, record={"repeats": repeats, "cuts": [
        {"dimension": f.cut.dimension, "within": f.cut.within.model_dump() if f.cut.within
         else None, "status": f.cut.status, "members": len(f.cut.members),
         "sql": [f.cut.sql_a, f.cut.sql_b]} for f in found if f.cut]})
