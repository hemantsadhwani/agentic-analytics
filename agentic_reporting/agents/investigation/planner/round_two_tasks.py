"""Round 2's tasks as code builds them: one per part that moved, and the playbook's own."""

from __future__ import annotations

from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.planner.available import RELATIONS
from agentic_reporting.agents.investigation.planner.moved_parts import Mover, _drill_cuts
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Task

PLAYBOOK_RULE = "added by the playbook rule"
PROMOTION_CUT = "promotion_type"


def _round2_task(run: Run, agent: str, ask: str, mover: Mover,
                 avail: dict[str, str]) -> tuple[Task | None, str]:
    if avail.get(agent, "").startswith("not available"):
        return None, f"{agent} is {avail[agent]}"
    t = Task(id="", agent=agent, ask=ask.strip(), round=2, mover=mover.label,
             mover_cut=mover.cut)
    if agent == "sales":
        if mover.nested:
            return None, (f"{mover.label} comes from a drill-down already; pick a mover of a "
                          "first-round cut")
        if not _drill_cuts(run, mover.cut, mover.label):
            return None, f"no cut can split {mover.label} further"
        t.within = Within(dimension=mover.cut, member=mover.label)
    elif agent == "documents":
        t.terms = [mover.label]
    elif agent == "relationships" and mover.cut not in RELATIONS:
        return None, f"the knowledge graph lists no members of a {mover.cut.replace('_', ' ')}"
    return t, ""


def _documents_for_movers(run: Run, top: list[Mover], avail: dict[str, str],
                          ask: str) -> Task | None:
    """One document search on the top movers' names (code adds it when round 2 has none)."""
    t, _ = _round2_task(run, "documents", ask, top[0], avail)
    if t is not None:
        t.terms = list(dict.fromkeys(m.label for m in top[:2]))
        t.mover = ", ".join(t.terms)
    return t


def round2_minimum(run: Run, top: list[Mover], avail: dict[str, str], tasks: list[Task]
                   ) -> tuple[list[Task], list[str]]:
    """The playbook's minimum for round 2 (``agents.yaml`` ``round2_minimum``), added by code
    when the model's tasks lack it, while the follow-up cap leaves room: a document search on
    the top movers' names; when a promotion ran at the same time, the biggest mover split by
    promotion type (the coincidence tested, not just listed); with a knowledge graph, what
    belongs to the biggest mover the graph can expand (``RELATIONS``: a product category,
    subcategory, sales territory group or country). Returns ``(added tasks, notes)``."""
    asks = {m.agent: m.ask for m in run.pb.agents.round2_minimum}
    room = run.caps.follow_up_tasks - len(tasks)
    added: list[Task] = []
    notes: list[str] = []
    if (room > 0 and "documents" in asks and not any(t.agent == "documents" for t in tasks)
            and (t := _documents_for_movers(run, top, avail, asks["documents"])) is not None):
        t.added_by = f"{PLAYBOOK_RULE} (a document search on the top movers' names)"
        added.append(t)
        notes.append("added a document search on the top movers' names")
        room -= 1
    if room > 0 and "sales" in asks and (t := _promotion_split(run, top[0], tasks, asks["sales"])):
        t.added_by = f"{PLAYBOOK_RULE} (a promotion ran at the same time: the mover split by " \
                     "promotion type)"
        added.append(t)
        notes.append(f"added a split of {top[0].label} by promotion type")
        room -= 1
    big = next((m for m in top if m.cut in RELATIONS), None)
    if (room > 0 and big is not None and "relationships" in asks
            and not any(t.agent == "relationships" for t in tasks)):
        t, _ = _round2_task(run, "relationships", asks["relationships"].format(mover=big.label),
                            big, avail)
        if t is not None:
            t.added_by = f"{PLAYBOOK_RULE} (what belongs to the biggest mover the graph can expand)"
            added.append(t)
            notes.append(f"added a relationships task on {big.label}")
    return added, notes


def promotions_eligible(run: Run) -> bool:
    """At least one promotion counts for this scope and these periods (code: the documents
    agent's own eligibility, whatever the model cited). False with no documents set up."""
    if run.docs is None:
        return False
    from agentic_reporting.agents.investigation.agents import eligible
    try:
        cands, _ = eligible(run, Task(id="", agent="documents", ask=""))
    except Exception:  # noqa: BLE001  no eligibility, no rule
        return False
    return any(c.source == "promotion" for c in cands)


def _promotion_split(run: Run, mover: Mover, tasks: list[Task], ask: str) -> Task | None:
    """The biggest mover split by promotion type (inside it, a drill-down mover too): a preset
    cut, no model call. None when no promotion is eligible, the cut is not allowed inside the
    mover, or a task already splits that mover: then the split is required of that task
    (``Task.require``), so it runs once, inside the model's own task."""
    if PROMOTION_CUT not in _drill_cuts(run, mover.cut, mover.label):
        return None
    if not promotions_eligible(run):
        return None
    same = [t for t in tasks if t.agent == "sales" and t.within is not None
            and t.within.member == mover.label]
    if same:
        if PROMOTION_CUT not in [*same[0].cuts, *same[0].require]:
            same[0].require.append(PROMOTION_CUT)
            same[0].added_by = "the playbook rule added the split by promotion type"
        return None
    return Task(id="", agent="sales", ask=ask.format(mover=mover.label), round=2,
                within=Within(dimension=mover.cut, member=mover.label), cuts=[PROMOTION_CUT],
                mover=mover.label, mover_cut=mover.cut)


def standard_follow_up(run: Run, top: list[Mover], avail: dict[str, str]) -> list[Task]:
    """The playbook's own follow-up, used when the model gives none."""
    out = []
    first = next((m for m in top if not m.nested), top[0])
    for s in run.pb.agents.standard_follow_up:
        if s.agent == "documents":
            t = _documents_for_movers(run, top, avail, s.ask)
        else:
            t, _ = _round2_task(run, s.agent, s.ask, first, avail)
        if t:
            t.added_by = f"{PLAYBOOK_RULE} (the follow-up model failed)"
            out.append(t)
    return out[:run.caps.follow_up_tasks]
