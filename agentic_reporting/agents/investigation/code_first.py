"""Code first, the planner only when needed (ADR-0035, 27 Dec 2026). No model in this module.

    mode           round 1                                      round 2
    when_needed    code: every split, forecast, documents       code when a split stands out, else the planner
    never          the same                                     code, always
    always         the planner (and the code minimum)           the planner

One split is one SQL query, so code measures every split the scope allows, instead of a model
guessing which to try. The page keeps the standard splits and each other split where one part
**stands out**: it holds at least ``min_share`` of the whole change and leads the next part by
``lead`` (``rules.yaml`` ``planner``). A split with one part says nothing about where, and a
baseline part ("No Discount") is not a place, so neither stands out. A percent has no shares:
nothing stands out, and the planner is asked.

The mode is ``rules.yaml``'s, or ``INVESTIGATE_PLANNER`` in the environment (Terraform:
``planner_mode``), or the ``Investigator``'s own (the eval's arms).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import cast

from agentic_reporting.agents.investigation import planner
from agentic_reporting.agents.investigation.dims import allowed
from agentic_reporting.agents.investigation.lines import direction
from agentic_reporting.agents.investigation.plan import Cut
from agentic_reporting.agents.investigation.playbook import PlannerMode, Playbook
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.core import progress

ENV = "INVESTIGATE_PLANNER"
MODES = ("when_needed", "always", "never")
SCAN_NOTE = "added by the playbook rule (every split, measured by code: no model call)"
FOLLOW_NOTE = f"{planner.PLAYBOOK_RULE} (the planner was not needed)"


def mode_of(pb: Playbook, override: str = "") -> PlannerMode:
    """The planner mode of a run: the override, else the environment, else the playbook."""
    mode = override or os.environ.get(ENV, "").strip() or pb.rules.planner.mode
    if mode not in MODES:
        raise ValueError(f"{ENV}={mode!r}: use one of {', '.join(MODES)}")
    return cast(PlannerMode, mode)


@dataclass(frozen=True)
class StandOut:
    """The part of one split that holds most of the change. ``share`` is of the whole change."""
    cut: str
    split: str
    part: str
    share: float
    values: tuple[float | None, float | None]


def stand_out(run: Run, cut: Cut | None) -> StandOut | None:
    """The part of ``cut`` that stands out, or None (the rule in the module's docstring)."""
    whole = run.total.change
    if cut is None or cut.status != "ok" or cut.within or not cut.dimension or not whole:
        return None
    if not run.scope.additive:
        return None
    parts = [m for m in cut.members if m.a or m.b]
    if len(parts) < 2:
        return None
    ranked = sorted(parts, key=lambda m: -(m.change or 0) / whole)
    top, share = ranked[0], (ranked[0].change or 0) / whole
    ahead = share - max(0.0, (ranked[1].change or 0) / whole)
    rule = run.pb.rules.planner
    if top.label in rule.baseline_parts or share < rule.min_share or ahead < rule.lead:
        return None
    return StandOut(cut.dimension, cut.dimension_label or cut.dimension, top.label, share,
                    (top.a, top.b))


# --- round 1 --------------------------------------------------------------------------------------

def plan(run: Run) -> tuple[list[Task], str, list[str]]:
    """Round 1 by code: one task that measures every split, then the standard plan's others."""
    with progress.stage("plan"):
        first = planner.round1_minimum(run)
        if first is not None:
            _every_split(run, first)
        rest, notes = planner.standard_plan(run, planner.availability(run, 1),
                                            reserved=1 if first is not None else 0)
    if first is not None:                      # the scan is the sales task
        rest = [t for t in rest if t.agent != "sales"]
    return [*([first] if first is not None else []), *rest], "standard", notes


def _every_split(run: Run, task: Task) -> None:
    """Add every other split the scope allows to round 1's minimum, claimed for it."""
    from agentic_reporting.agents.investigation.agents import cut_key
    run.kept_cuts = list(task.cuts)
    more = [c for c in allowed(run.scope, run.db) if c not in task.cuts]
    task.cuts, task.added_by = [*task.cuts, *more], SCAN_NOTE
    run.minimum_cuts = list(task.cuts)
    for c in more:
        run.claim(cut_key(c, None), task.id)


def keep_what_stands_out(run: Run, res: Result) -> Result:
    """The scan's findings worth showing: the standard splits, and each other split where a part
    stands out, unless a kept split already says it (France by country, France by region)."""
    if not run.kept_cuts:
        return res
    kept: list[Found] = []
    said: set[tuple[str, tuple[float | None, float | None]]] = set()
    for f in res.found:
        top = stand_out(run, f.cut)
        key = (top.part, top.values) if top else None
        if f.cut is not None and f.cut.dimension not in run.kept_cuts and (
                key is None or key in said):
            continue
        kept.append(f)
        if key is not None:
            said.add(key)
    res.found = kept
    return res


# --- round 2 --------------------------------------------------------------------------------------

def clearest(run: Run, found: list[Found]) -> StandOut | None:
    """Of the checked splits where a part stands out, the one whose part is nearest to the whole
    change (100%); the first such split on a tie."""
    tops = [t for f in found if f.wire.status == "ok" and f.wire.checked
            and (t := stand_out(run, f.cut)) is not None]
    return min(tops, key=lambda t: abs(t.share - 1.0), default=None)


def why(run: Run, top: StandOut | None) -> str:
    """The page's one line on who chose the next step."""
    if top is None:
        return "Planner called: no part of any split stands out."
    size = "more than the whole" if top.share > 1 else f"{100 * top.share:.0f}% of the"
    return f"Planner not needed: {top.part} holds {size} {direction(run.total.change)} (by {top.split})."


def follow_up(run: Run, found: list[Found]) -> tuple[list[Task], str, list[str]]:
    """Round 2: the planner's own when the mode or the evidence asks for it, else code's."""
    if run.planner_mode == "always":
        return planner.follow_up(run, found)
    top = clearest(run, found)
    if run.planner_mode == "when_needed":
        run.board.plan_note = why(run, top)
        if top is None:
            return planner.follow_up(run, found)
    else:
        run.board.plan_note = "Planner switched off: code chose every step."
    return _code_follow_up(run, found)


def _code_follow_up(run: Run, found: list[Found]) -> tuple[list[Task], str, list[str]]:
    """The playbook's standard second round: split the biggest mover, search the documents for
    the movers' names, list what belongs to the mover. The splits are preset: no model picks."""
    tops = planner.movers(run, found)
    if not tops or run.caps.follow_up_tasks == 0:
        return [], "none", ["no second round: no checked part moved with the total"]
    avail = planner.availability(run, 2)
    tasks = planner.standard_follow_up(run, tops, avail)
    for t in tasks:
        t.added_by = FOLLOW_NOTE
        if t.agent == "sales" and t.within is not None:
            options = planner.drill_cuts(run, t.within.dimension, t.within.member)
            standard = [c for c in run.pb.agents.standard_cuts if c in options]
            t.cuts = (standard or options)[:run.caps.cuts_per_task]
    added, notes = planner.round2_minimum(run, tops, avail, tasks)
    tasks += added
    for t in tasks:
        t.id = run.new_id()
    return tasks, "code", notes


def round1(run: Run) -> tuple[list[Task], str, list[str]]:
    """Round 1 in the run's mode."""
    return planner.plan(run) if run.planner_mode == "always" else plan(run)

