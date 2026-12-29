"""The relationships specialist: what belongs to the part that moved, from the knowledge graph."""

from __future__ import annotations

from agentic_reporting.agents.investigation.planner import RELATIONS
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.agents.investigation.wire import WireFinding, WireTable


def relationships(run: Run, task: Task) -> Result:
    """The names that belong to the part that moved, from the knowledge graph."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.graph_chat import graph_answer
    if run.graph is None:
        return Result(task.id, "failed", note="no knowledge graph is set up here")
    if not task.mover or task.mover_cut not in RELATIONS:
        return Result(task.id, "failed", note="no name to look up in the knowledge graph")
    q = RELATIONS[task.mover_cut].format(m=task.mover)
    if not run.claim(("relationships", q), task.id):
        return Result(task.id, "skipped", note="Already answered in this investigation.")
    run.board.step(task, q)
    _, idx = knowledge(run.db)
    ans = graph_answer(q, idx, run.graph, run.db)
    rec = {"question": q, "status": ans.status, "cypher": ans.cypher, "rows": len(ans.rows)}
    if ans.status != "answered":
        w = WireFinding(task_id=task.id, agent="relationships", title=f"What belongs to "
                        f"{task.mover}", status="failed", note=ans.text[:300])
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    names = sorted({str(r[-1]) for r in ans.rows if r and r[-1] is not None})
    kind = q.split(" are in ")[0].replace("Which ", "")
    # names only, no numbers (no count either: the writer's number check would see an
    # unbound number); the table lists every name
    lines = [f"{task.mover} holds these {kind}: {', '.join(names[:12])}"
             + (", and more (the table lists every one)" if len(names) > 12 else "") + "."] if names else []
    w = WireFinding(task_id=task.id, agent="relationships", title=f"What belongs to {task.mover}",
                    status="ok" if names else "nothing", lines=lines,
                    table=WireTable(columns=list(ans.columns), rows=[list(r) for r in ans.rows]),
                    queries=[ans.cypher] if ans.cypher else [])
    return Result(task.id, "done", found=[Found(wire=w, rows=[{"name": n} for n in names])],
                  record=rec)
