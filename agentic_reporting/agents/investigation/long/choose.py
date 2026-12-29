"""What to test next. Code first; the planner model only while no part stands out (ADR-0035, 0045).

    round 1     what similar past cases pointed at, then every split, the forecast, the documents
    round 2     inside the part that stands out; with it ``code_first.follow_up``: code's own when
                a part stands out, else the planner's
    round 3+    the planner's again, on everything found so far

The planner picks a part and an agent. Code turns that into tests nobody ran yet: which splits
inside the part are still unmeasured is a fact, so no model is asked for it. When the planner has
no fresh idea, code takes the biggest part that still has an unmeasured split. No task left at all
means the investigation is finished.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.agents.investigation import code_first, planner
from agentic_reporting.agents.investigation.agents import cut_key
from agentic_reporting.agents.investigation.dims import allowed, by_name
from agentic_reporting.agents.investigation.long.cases import Place
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Task
from agentic_reporting.data.query import run_query

PARTS_READ = 10_000    # far more than any split has
PAST_ASK = "Does the part a similar past case pointed at hold today's change too?"
PAST_NOTE = "added by the playbook rule (a similar past case pointed here: tested first, on today's data)"
PLACE_NOTE = f"{planner.PLAYBOOK_RULE} (the part that stands out: look inside it first)"
MORE_NOTE = f"{planner.PLAYBOOK_RULE} (splits of this part that nobody measured yet)"


@dataclass
class Chosen:
    tasks: list[Task]
    source: str
    notes: list[str] = field(default_factory=list)


def next_tasks(run: Run, found: list[Found], number: int, places: list[Place]) -> Chosen:
    """The tasks of round ``number``. ``places``: where similar past cases pointed (round 1 only)."""
    if number == 1:
        tasks, source, notes = code_first.round1(run)
        return Chosen([*_past_first(run, tasks, places), *tasks], source, notes)
    choose = code_first.follow_up if number == 2 else planner.follow_up
    tasks, source, notes = choose(run, found)
    fresh = [task for task in [*_inside_the_place(run, found), *tasks] if _make_fresh(run, task)]
    if not any(task.agent == "sales" for task in fresh):
        fresh += _biggest_unmeasured(run, found)
    for task in fresh:
        task.round = number
    return Chosen(fresh[:run.caps.tasks_per_round], source, notes)


# --- round 1: past cases ---------------------------------------------------------------------------

def _past_first(run: Run, tasks: list[Task], places: list[Place]) -> list[Task]:
    """One task for each place that can be tested in this scope. A split that moves to such a task
    leaves the scan, so nothing is measured twice."""
    out: list[Task] = []
    options = allowed(run.scope, run.db)
    for place in dict.fromkeys(places):
        if place.within_cut and not _is_a_part(run, place.within_cut, place.within_part or ""):
            continue
        within = (Within(dimension=place.within_cut, member=place.within_part or "")
                  if place.within_cut else None)
        can = planner._drill_cuts(run, within.dimension, within.member) if within else options
        key = cut_key(place.cut, within)
        if place.cut not in can or any(cut_key(task.cuts[0], task.within) == key for task in out):
            continue
        task = Task(id=run.new_id(), agent="sales", ask=PAST_ASK, cuts=[place.cut], within=within,
                    added_by=PAST_NOTE)
        if within is None:
            _leave_the_scan(run, tasks, place.cut)
        out.append(task)
    return out


def _is_a_part(run: Run, cut: str, part: str) -> bool:
    """True when the warehouse holds ``part`` under the split ``cut`` today. The name comes from an
    old case: until the data itself says it, it is text, and it goes nowhere."""
    if cut not in allowed(run.scope, run.db):
        return False
    table, column = by_name(cut).column.split(".")
    parts = run_query(run.db, f"SELECT DISTINCT {column} FROM {table}", row_cap=PARTS_READ)
    return [part] in parts.rows


def place_in(tasks: Iterable[Task], place: Place) -> bool:
    """True when one of ``tasks`` tests this place because of a past case."""
    within = (place.within_cut, place.within_part)
    return any(task.added_by == PAST_NOTE and task.cuts == [place.cut] and within == (
        (task.within.dimension, task.within.member) if task.within else (None, None))
        for task in tasks)


def _leave_the_scan(run: Run, tasks: list[Task], cut: str) -> None:
    for task in tasks:
        if task.id == run.minimum_task and len(task.cuts) > 1:
            task.cuts = [name for name in task.cuts if name != cut]
    run.kept_cuts = [name for name in run.kept_cuts if name != cut]
    run.measured.pop(cut_key(cut, None), None)


# --- later rounds: only what nobody measured -----------------------------------------------------------

def _unmeasured(run: Run, within: Within, wanted: list[str]) -> list[str]:
    return [cut for cut in dict.fromkeys(wanted) if cut_key(cut, within) not in run.measured]


def _splits_for(run: Run, within: Within, wanted: list[str]) -> list[str]:
    """The next splits to measure inside ``within``: the wanted ones, else the standard ones first."""
    options = planner._drill_cuts(run, within.dimension, within.member)
    standard = [cut for cut in run.pb.agents.standard_cuts if cut in options]
    new = _unmeasured(run, within, [cut for cut in wanted if cut in options])
    return (new or _unmeasured(run, within, [*standard, *options]))[:run.caps.cuts_per_task]


def _make_fresh(run: Run, task: Task) -> bool:
    """Give the task work nobody did yet and claim it; False when there is none."""
    keys: list[Any]
    if task.agent == "sales" and task.within is not None:
        task.cuts, task.require = _splits_for(run, task.within, [*task.cuts, *task.require]), []
        keys = [cut_key(cut, task.within) for cut in task.cuts]
    elif task.agent == "documents":
        keys = [("documents", tuple(task.terms))]
    elif task.agent == "relationships" and task.mover_cut in planner.RELATIONS:
        keys = [("relationships", planner.RELATIONS[task.mover_cut].format(m=task.mover))]
    else:
        return False
    return bool(keys) and all([run.claim(key, task.id) for key in keys])


def _inside_the_place(run: Run, found: list[Found]) -> list[Task]:
    """The part that stands out most clearly, when nobody has looked inside it yet. The quick
    investigation drills into the biggest mover, which can be another part."""
    top = code_first.clearest(run, found)
    if top is None or _looked_inside(found, top.cut, top.part):
        return []
    return [_drill_task(run, top.cut, top.part, PLACE_NOTE)]


def _looked_inside(found: list[Found], cut: str, part: str) -> bool:
    return any(f.cut is not None and f.cut.within is not None and f.wire.checked
               and (f.cut.within.dimension, f.cut.within.member) == (cut, part) for f in found)


def _drill_task(run: Run, cut: str, part: str, note: str) -> Task:
    return Task(id=run.new_id(), agent="sales", within=Within(dimension=cut, member=part), mover=part,
                mover_cut=cut, added_by=note, ask=f"Where inside {part} did the change happen?")


def _biggest_unmeasured(run: Run, found: list[Found]) -> list[Task]:
    """One task on the biggest part that still has a split nobody measured."""
    for mover in planner.movers(run, found):
        if mover.nested:
            continue
        task = _drill_task(run, mover.cut, mover.label, MORE_NOTE)
        if _make_fresh(run, task):
            return [task]
    return []
