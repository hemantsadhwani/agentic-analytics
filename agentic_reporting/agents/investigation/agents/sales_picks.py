"""What the sales model may choose: which splits, and which part to look inside. Code checks each pick."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation import cuts as cutmod
from agentic_reporting.agents.investigation.dims import allowed, by_name
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.planner import ModelAsk, ask_model, scope_lines
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Task, cut_picks_model, drill_picks_model
from agentic_reporting.core import progress
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

PICK_TOKENS = 400


def _within_scope(run: Run, within: Within | None) -> Any:
    if within is None:
        return run.scope
    f = cutmod._within_filter(within, run.scope, run.db, DEFAULT_METRICS)
    return run.scope.model_copy(update={"filters": [*run.scope.filters, f]})


def pick_cuts(run: Run, task: Task, options: list[str]) -> tuple[list[str], str]:
    """The model picks cuts from ``options`` (told which ones round 1's minimum measures);
    checked; one repair; else nothing is added when the minimum ran (the standard splits
    stand), or the standard cuts when it did not (a drill-down task, or no minimum)."""
    most = run.caps.cuts_per_task
    schema = cut_picks_model(options, most)
    system = run.pb.prompt("cuts", max_cuts=most)
    user = "\n".join([
        f"QUESTION: {run.question}", f"ASK: {task.ask}", "SCOPE (resolved by code):",
        *[f"- {x}" for x in scope_lines(run)],
        *([f"INSIDE: {by_name(task.within.dimension).label} = {task.within.member}"]
          if task.within else []),
        "CUTS (name: what it splits by):", *[f"- {c}: {by_name(c).label}" for c in options],
        *(["ALREADY MEASURED (by code; do not pick): "
           + ", ".join(c for c in run.minimum_cuts if c in options)]
          if task.within is None and run.minimum_cuts else []),
        *(["PROBLEMS:", *[f"- {p}" for p in task.problems]] if task.problems else []),
        "", "Return the picks as JSON only."])

    def validate(p: Any) -> tuple[list[str], list[str]]:
        picks = list(dict.fromkeys(p.cuts))
        bad = [c for c in picks if c not in options]
        return picks, ([f"not in CUTS: {bad}"] if bad else []) + (
            [] if picks else ["pick at least one cut"])

    with progress.stage("pick_cuts"):
        picks, source, _, rec = ask_model(run, ModelAsk("cuts", system, user, schema, PICK_TOKENS),
                                          validate)
    task_rec = run.record.setdefault("tasks", {}).setdefault(task.id, {})
    task_rec.setdefault("picks", []).append({"kind": "cuts", "source": source, **rec})
    if picks is None:
        if run.minimum_cuts and task.within is None:   # the standard splits ran already
            return [], "standard"
        std = [c for c in run.pb.agents.standard_cuts if c in options][:most]
        return std or options[:most], "standard"
    return picks[:most], source


def _inside_options(run: Run, found: list[Found]) -> dict[str, tuple[str, str, list[str]]]:
    """"channel: Reseller" -> (cut, member, cuts allowed inside it), for the top two members of
    each checked-ok cut that moved with the total (never "(none)" or the folded others)."""
    out: dict[str, tuple[str, str, list[str]]] = {}
    for f in found:
        c = f.cut
        if c is None or c.status != "ok" or c.dimension is None or c.within is not None:
            continue
        for m in sorted((m for m in c.members if (m.share or 0) > 0
                         and m.label != cutmod.NO_LABEL), key=lambda m: -(m.share or 0))[:2]:
            w = Within(dimension=c.dimension, member=m.label)
            try:
                inside = allowed(_within_scope(run, w), run.db)
            except Exception:  # noqa: BLE001  a member that cannot be a filter offers no drill
                continue
            if inside:
                out[f"{c.dimension_label}: {m.label}"] = (c.dimension, m.label, inside)
    return out


def pick_drills(run: Run, task: Task, found: list[Found]) -> tuple[list[tuple[Within, str]], str]:
    """The model picks parts to look inside, and how to split each; checked, one repair, else none."""
    opts = _inside_options(run, found)
    most = run.caps.drills_per_task
    if not opts or most == 0:
        return [], "none"
    every = sorted({c for _, _, cs in opts.values() for c in cs})
    schema = drill_picks_model(list(opts), every, most)
    system = run.pb.prompt("drills", max_drills=most)
    results = [line for f in found if f.cut is not None and f.cut.status == "ok"
               for line in [f.wire.title, *[f"  {x}" for x in f.wire.lines]]]
    user = "\n".join([
        f"QUESTION: {run.question}", f"ASK: {task.ask}", "RESULTS (written by code):", *results,
        "INSIDE (a part you may split again):", *[f"- {k}" for k in opts],
        "CUTS (name: what it splits by):", *[f"- {c}: {by_name(c).label}" for c in every],
        "", "Return the drill-downs as JSON only (an empty list is fine)."])

    def validate(p: Any) -> tuple[list[tuple[Within, str]], list[str]]:
        out, problems = [], []
        for d in p.drills:
            cut, member, inside = opts[d.inside]
            if d.cut not in inside:
                problems.append(f"{d.cut} cannot split {d.inside} (allowed: {inside})")
            elif (Within(dimension=cut, member=member), d.cut) not in out:
                out.append((Within(dimension=cut, member=member), d.cut))
        return out[:most], problems

    with progress.stage("pick_drills"):
        drills, source, _, rec = ask_model(run, ModelAsk("drills", system, user, schema, PICK_TOKENS),
                                           validate)
    run.record.setdefault("tasks", {}).setdefault(task.id, {}).setdefault("picks", []).append(
        {"kind": "drills", "source": source, **rec})
    return (drills or []), (source if drills is not None else "none (model failed)")
