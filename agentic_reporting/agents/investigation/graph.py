"""The investigation as a LangGraph graph: plan, fan out, check, one more round, write, record.

    START → plan ─Send×n→ work ─→ check → follow_up ─Send×m→ work2 → check2 → write → record → END
                                                  └──(no tasks)──────────────────↗

* **Fan-out** with ``Send``: one ``work`` run per task, in parallel on LangGraph's threads
  (``max_concurrency=6``). LangGraph copies the context into each thread, so progress events
  keep working there. Each task runs inside ``progress.task(...)`` and under a time limit
  (``limits.bounded``): a task that raises or is late becomes ``failed`` with a plain note and
  never blocks the others; a late result is ignored.
* **Typed state**, with a reducer that appends results (``results``). A retry appends a newer
  result for the same task; readers take the latest per task.
* **No checkpointer in this release**: a run lasts seconds, inside one request, and never
  waits for a person; its run record is the durable trace. ``build(checkpointer=...)`` is the
  one place to pass one later (the report graph's DynamoDB checkpointer would fit).
* **Live state**: after the plan, when each task starts and ends, and at the end, the whole
  ``WireInvestigation`` is sent with ``progress.update`` (only when a stream listens).
"""

from __future__ import annotations

import operator
import time
from datetime import date, timedelta
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig

from agentic_reporting.agents.investigation import agents, checker, code_first, record, writer
from agentic_reporting.agents.investigation.limits import CapReached, bounded
from agentic_reporting.agents.investigation.run import Gap, Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.core import progress, tracing

MAX_CONCURRENCY = 6


class State(TypedDict, total=False):
    round: int
    tasks: list[Task]
    results: Annotated[list[Result], operator.add]
    written: Any


class Work(TypedDict):
    task: Task


class _TaskFailed(Exception):
    """Raised inside ``progress.task`` so the stream's ``task_finished`` says ok=False."""


def _run(config: RunnableConfig) -> Run:
    return config["configurable"]["run"]


def latest(results: list[Result]) -> dict[str, Result]:
    out: dict[str, Result] = {}
    for r in results:
        out[r.task_id] = r
    return out


def found_in(run: Run, results: list[Result]) -> list[Found]:
    """What the tasks found, in the order of the plan; for a task that ran twice, its last result."""
    by = latest(results)
    return [f for tid in run.board.tasks if tid in by for f in by[tid].found]


# --- one task ---------------------------------------------------------------------------------------

def attempt(run: Run, task: Task) -> Result:
    """Run ``task`` under its time limit. Never raises: a late, capped or broken task is a
    ``failed`` result with a plain note. Its findings are not checked yet."""
    t0 = time.perf_counter()
    budget = min(run.meter.task_timeout(),
                 max(0.0, run.caps.writer_start_seconds - run.meter.elapsed()))
    value, err, late = bounded(lambda: agents.execute(run, task), budget, f"investigate-{task.id}")
    ms = int((time.perf_counter() - t0) * 1000)
    if late:
        return Result(task.id, "failed", ms=ms, unfinished=True,
                      note=f"did not finish within {budget:.0f} s")
    if isinstance(err, CapReached):
        return Result(task.id, "failed", ms=ms, unfinished=True, note=f"stopped: {err}")
    if err is not None:
        return Result(task.id, "failed", ms=ms,
                      note=f"failed: {type(err).__name__}: {str(err)[:160]}")
    value.ms = ms
    return value


def run_one(run: Run, task: Task) -> Result:
    """``attempt`` the task, check what it found, report it to the board and the stream."""
    run.board.start(task)
    res: Result | None = None
    try:
        with progress.task(task.id, task.agent, task.label):
            run.board.publish(run.meter)
            record.log(run.id, "task_started", task=task.id, agent=task.agent, round=task.round)
            res = attempt(run, task)
            if res.unfinished:
                run.board.unfinished_add(f"{task.label} ({task.id}): {res.note}")
            for f in res.found:
                checker.check_finding(f, run)
            status = res.status if res.status in ("done", "skipped") else "failed"
            tracing.annotate(status=status, round=task.round, findings=len(res.found),
                             checked=sum(1 for f in res.found if f.wire.checked),
                             unfinished=res.unfinished or None)
            run.board.finish(task, status, res.ms, res.note, res.found)
            if status == "failed":
                raise _TaskFailed(res.note)
    except _TaskFailed:
        pass
    record.log(run.id, "task_finished", task=task.id, agent=task.agent, status=task.status,
               ms=task.ms, note=task.note, findings=len(res.found) if res else 0)
    run.board.publish(run.meter)
    return res  # type: ignore[return-value]


# --- nodes -------------------------------------------------------------------------------------------

def plan_node(state: State, config: RunnableConfig) -> dict[str, Any]:
    run = _run(config)
    with tracing.observation("planner", as_type="agent", metadata={"round": 1}):
        tasks, source, notes = code_first.round1(run)
        tracing.annotate(plan_source=source, tasks=len(tasks))
    run.notes += notes
    run.board.plan_source = source
    run.board.add(tasks)
    run.board.status = "running"
    record.log(run.id, "plan", source=source, tasks=[(t.id, t.agent, t.status) for t in tasks],
               notes=notes)
    run.board.publish(run.meter)
    return {"round": 1, "tasks": tasks}


def fan_out(state: State) -> Any:
    from langgraph.types import Send
    todo = [t for t in state.get("tasks", []) if t.status == "queued"]
    node = "work" if state.get("round", 1) == 1 else "work2"
    if not todo:
        return "check" if node == "work" else "write"
    return [Send(node, {"task": t}) for t in todo]


def work_node(state: Work, config: RunnableConfig) -> dict[str, Any]:
    return {"results": [run_one(_run(config), state["task"])]}


def check_node(state: State, config: RunnableConfig) -> dict[str, Any]:
    """Each finding was checked as its task ended; here a failed pick gets its one retry."""
    run = _run(config)
    by = latest(state.get("results", []))
    retries = []
    for t in state.get("tasks", []):
        r = by.get(t.id)
        if r is None or t.id in run.retried or r.unfinished:
            continue
        problems = checker.needs_retry(r.found)
        if problems and run.meter.elapsed() < run.caps.writer_start_seconds:
            run.retried.add(t.id)
            t.problems = problems
            record.log(run.id, "retry", task=t.id, problems=problems)
            retries.append(run_one(run, t))
    return {"results": retries} if retries else {}


def follow_up_node(state: State, config: RunnableConfig) -> dict[str, Any]:
    run = _run(config)
    if run.caps.rounds < 2:
        return {"round": 2, "tasks": []}
    if run.meter.elapsed() >= run.caps.writer_start_seconds:
        run.board.unfinished_add("round 2 (the writer starts by "
                                 f"{run.caps.writer_start_seconds:.0f} s)")
        return {"round": 2, "tasks": []}
    found = found_in(run, state.get("results", []))
    with tracing.observation("planner", as_type="agent", metadata={"round": 2}):
        tasks, source, notes = code_first.follow_up(run, found)
        tracing.annotate(plan_source=source, tasks=len(tasks))
    run.notes += notes + [f"round 2: {source}"]
    if run.planner_mode == "when_needed" and source in ("model", "repaired"):
        run.board.plan_source = "planner"
    live = tasks[:run.caps.tasks_per_round]
    run.board.add(live)
    record.log(run.id, "follow_up", source=source, tasks=[(t.id, t.agent, t.mover) for t in live])
    run.board.publish(run.meter)
    return {"round": 2, "tasks": live}


def write_node(state: State, config: RunnableConfig) -> dict[str, Any]:
    run = _run(config)
    run.board.status = "writing"
    run.board.publish(run.meter)
    found = found_in(run, state.get("results", []))
    with tracing.observation("writer", as_type="agent"):
        w = writer.write(run, found)
        tracing.annotate(answer_mode=w.answer_mode, check_ok=w.check.get("ok"))
    record.log(run.id, "written", answer_mode=w.answer_mode, check_ok=w.check.get("ok"))
    return {"written": w}


def record_node(state: State, config: RunnableConfig) -> dict[str, Any]:
    run = _run(config)
    run.board.status = "partial" if run.board.unfinished else "done"
    wire = run.board.final = run.board.wire(run.meter)
    record.save(config["configurable"].get("store"), run, state.get("written"), wire,
                state.get("results", []))
    run.board.publish(wire=wire)        # the stream's last state equals the answer's
    return {}


def build(checkpointer: Any = None) -> Any:
    """The compiled graph. ``checkpointer``: none in release 1 (see the module docstring)."""
    from langgraph.graph import END, START, StateGraph
    g = StateGraph(State)
    g.add_node("plan", plan_node)
    g.add_node("work", work_node)
    g.add_node("check", check_node)
    g.add_node("follow_up", follow_up_node)
    g.add_node("work2", work_node)
    g.add_node("check2", check_node)
    g.add_node("write", write_node)
    g.add_node("record", record_node)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["work", "check"])
    g.add_edge("work", "check")
    g.add_edge("check", "follow_up")
    g.add_conditional_edges("follow_up", fan_out, ["work2", "write"])
    g.add_edge("work2", "check2")
    g.add_edge("check2", "write")
    g.add_edge("write", "record")
    g.add_edge("record", END)
    return g.compile(checkpointer=checkpointer)


_GRAPH: Any = None


def graph() -> Any:
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build()
    return _GRAPH


def execute(run: Run, store: Any = None) -> dict[str, Any]:
    """Run the graph to the end; returns its final state."""
    return graph().invoke({}, config={"configurable": {"run": run, "store": store},
                                      "max_concurrency": MAX_CONCURRENCY})


# --- data gaps (code) ---------------------------------------------------------------------------------

def gaps(run_scope: Any, pp: Any, db: Any) -> list[Gap]:
    """Per period, each source that has no data for part of it (by its first and last dates)."""
    from agentic_reporting.agents.investigation.completeness import _dataset, first_dates
    from agentic_reporting.agents.sales_chat.chat import knowledge, last_dates
    g, _ = knowledge(db)
    node = g.nodes[f"metric:{run_scope.metric}"]
    col = node.get("time_column")
    if not col:
        return []
    last, first = last_dates(db, col, g), first_dates(db, col, g)
    ds = _dataset(g, node["table"])
    by_col = f"{ds['name']}.{ds['complete_by']}" if ds else None
    for f in run_scope.filters:
        if by_col and f.column == by_col:
            last = {k: v for k, v in last.items() if k in f.values}
            first = {k: v for k, v in first.items() if k in f.values}
    out = []
    for name, p in (("a", pp.a), ("b", pp.b)):
        s, e = date.fromisoformat(p.start), date.fromisoformat(p.end)
        days = (e - s).days + 1
        for k, d in sorted(last.items()):
            if d < e:
                missing = (e - max(d, s - timedelta(days=1))).days
                out.append(Gap(k, name, min(missing, days), days, last=d.isoformat()))
        for k, d in sorted(first.items()):
            if d > s:
                missing = (min(d, e + timedelta(days=1)) - s).days
                out.append(Gap(k, name, min(missing, days), days, first=d.isoformat()))
    return out
