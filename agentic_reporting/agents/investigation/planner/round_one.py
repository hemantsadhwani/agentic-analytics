"""Round 1: the standard splits first, then what the model plans, else the standard plan."""

from __future__ import annotations

from agentic_reporting.agents.investigation.planner.asks import (
    REWORDED,
    ask_problems,
    cause_ask_problems,
    scope_lines,
    standard_ask,
)
from agentic_reporting.agents.investigation.planner.available import _relation_target, availability
from agentic_reporting.agents.investigation.planner.model_call import ModelAsk, ask_model
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Plan, PlannedTask, Task
from agentic_reporting.core import progress

PLAN_TOKENS = 700
MINIMUM_NOTE = "added by the playbook rule (the standard splits, run by code: no model call)"


def plan(run: Run) -> tuple[list[Task], str, list[str]]:
    """Round 1: ``(tasks, plan_source, notes)``; round 1's minimum first, in every source."""
    minimum = round1_minimum(run)
    reserved = 1 if minimum is not None else 0
    first = [minimum] if minimum is not None else []
    lead = ([f"added the standard splits ({', '.join(minimum.cuts)}) by the playbook rule"]
            if minimum is not None else [])
    most = max(1, run.caps.tasks_per_round - reserved)
    avail = availability(run, 1)
    system = run.pb.prompt("planner", catalogue=run.pb.catalogue())
    user = "\n".join([f"QUESTION: {run.question}", "SCOPE (resolved by code):",
                      *[f"- {x}" for x in scope_lines(run)], "AVAILABLE:",
                      *[f"- {a}: {v}" for a, v in avail.items()],
                      "", "Return the plan as JSON only."])
    names = {v for f in run.scope.filters for v in f.values}
    seen_calls: list[int] = []
    reworded: set[int] = set()

    def validate(p: Plan) -> tuple[list[PlannedTask], list[str]]:
        seen_calls.append(1)
        problems: list[str] = []
        seen = set()
        for t in p.tasks:
            if causes := cause_ask_problems(t.ask, run):
                if len(seen_calls) == 1:        # one repair with the problem quoted
                    problems += causes
                else:                           # still there: the catalogue's ask instead
                    t.ask = standard_ask(run, t.agent, 1)
                    reworded.add(id(t))
            problems += ask_problems(t.ask, run, names)
            key = (t.agent, " ".join(t.ask.lower().split()))
            if key in seen:
                problems.append(f"the task {t.agent}: {t.ask[:60]!r} is listed twice")
            seen.add(key)
        if len(p.tasks) > most:
            problems.append(f"{len(p.tasks)} tasks: at most {most}")
        return p.tasks, problems

    with progress.stage("plan"):
        planned, source, problems, rec = ask_model(
            run, ModelAsk("planner", system, user, Plan, PLAN_TOKENS), validate)
    run.record["planner"] = {**rec, "source": source, "problems": problems}
    if planned is None:
        tasks, notes = standard_plan(run, avail, reserved)
        reason = ("the model-call limit was reached" if rec.get("cap") else
                  "the planner's plan failed twice" if problems else "the planner failed")
        return first + tasks, "standard", [f"standard plan: {reason}", *lead, *notes]
    tasks, notes = _to_tasks(run, planned, avail, reworded, reserved)
    if reworded:
        notes.append(f"{len(reworded)} ask(s) reworded by the playbook rule (a cause word)")
    run.record["planner"]["reasoning"] = rec["attempts"][-1]["reply"].get("reasoning")
    return first + tasks, "planner", [*lead, *notes]


def round1_minimum(run: Run) -> Task | None:
    """Round 1's minimum (``agents.yaml`` ``round1_minimum``): a sales task with the first
    ``cuts_per_task`` standard cuts this scope allows, plus a split the question names, preset
    (no model call). Its cuts are claimed for it now, before any task runs, so no other task
    measures them again. None when the playbook has no minimum or the scope allows none."""
    spec = run.pb.agents.round1_minimum
    if spec is None:
        return None
    from agentic_reporting.agents.investigation.agents import cut_key
    from agentic_reporting.agents.investigation.dims import allowed
    options = allowed(run.scope, run.db)
    std = [c for c in run.pb.agents.standard_cuts if c in options][:run.caps.cuts_per_task]
    cuts = list(dict.fromkeys([*(c for c in run.named_cuts if c in options), *std]))
    if not cuts:
        return None
    t = Task(id=run.new_id(), agent="sales", ask=spec.ask, round=1, cuts=cuts,
             added_by=MINIMUM_NOTE)
    run.minimum_task, run.minimum_cuts = t.id, cuts
    for c in cuts:
        run.claim(cut_key(c, None), t.id)
    return t


def standard_plan(run: Run, avail: dict[str, str], reserved: int = 0
                  ) -> tuple[list[Task], list[str]]:
    planned = [PlannedTask(agent=s.agent, ask=s.ask) for s in run.pb.agents.standard_plan]
    return _to_tasks(run, planned, avail, reserved=reserved)


def _to_tasks(run: Run, planned: list[PlannedTask], avail: dict[str, str],
              reworded: set[int] | None = None, reserved: int = 0) -> tuple[list[Task], list[str]]:
    """Code's part: per-agent limits, availability, the sales task, the relationships target.
    ``reserved``: the round's tasks code adds itself (round 1's minimum), counted in the cap."""
    notes: list[str] = []
    per = run.pb.rules.per_agent
    count: dict[str, int] = {}
    out: list[Task] = []
    for p in planned:
        count[p.agent] = count.get(p.agent, 0) + 1
        if count[p.agent] > per.get(p.agent, 1):
            notes.append(f"dropped a {p.agent} task: at most {per.get(p.agent, 1)} a round")
            continue
        t = Task(id=run.new_id(), agent=p.agent, ask=p.ask.strip(), round=1)
        if id(p) in (reworded or set()):
            t.added_by = REWORDED
        if avail.get(p.agent, "").startswith("not available"):
            t.status, t.note = "skipped", avail[p.agent].replace("not available: ", "")
        elif p.agent == "relationships":
            target = _relation_target(run)
            if target:
                t.mover, t.mover_cut = target
        out.append(t)
    if not any(t.agent == "sales" and t.status != "skipped" for t in out):
        std = next(s for s in run.pb.agents.standard_plan if s.agent == "sales")
        out.insert(0, Task(id=run.new_id(), agent="sales", ask=std.ask, round=1))
        notes.append("added a sales task: one always runs")
    live = [t for t in out if t.status != "skipped"]
    cap = max(1, run.caps.tasks_per_round - reserved)
    for t in live[cap:]:
        t.status, t.note = "skipped", f"more than {run.caps.tasks_per_round} tasks in a round"
    return out, notes
