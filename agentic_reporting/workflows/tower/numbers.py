"""One Operations row for each step of a case in which an agent worked (``core/ops.py``).

    with counted(bench, event):         # around one step
        ...

The row says which agent, which release, how long, how much, and whether the step ended well. The same rows
feed the Operations page and the numbers on the Agents page. A step that runs again finds its result kept, so
no agent works, and it leaves no row. A review counts only for the case that paid for it (``review.py``).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from agentic_reporting.core import ops, trace_view, tracing
from agentic_reporting.workflows.tower import store
from agentic_reporting.workflows.tower.bench import Bench
from agentic_reporting.workflows.tower.board import rows_of
from agentic_reporting.workflows.tower.records import Case

KEPT_IN_LEDGER = ("investigate", "propose")


@contextmanager
def counted(bench: Bench, event: dict[str, Any]) -> Iterator[None]:
    """Time the block and write its row. An error counts as one and is raised unchanged."""
    case = _case_to_work_on(bench, event)
    if case is None:
        yield
        return
    tracing.last_trace_id(clear=True)       # this worker did another case before
    began, failed = time.perf_counter(), False
    try:
        yield
    except Exception:
        failed = True
        raise
    finally:
        _write(bench, case, event["step"], time.perf_counter() - began, failed)


def _case_to_work_on(bench: Bench, event: dict[str, Any]) -> Case | None:
    """The case, when this step asks an agent and has not done so before."""
    step = event["step"]
    if step not in ops.ROUTE_OF_STEP:
        return None
    case = store.read(bench.state, event["owner"], event["case"])
    if case is None or case.status == "close" or (step == "review" and case.review is not None):
        return None
    return None if step in KEPT_IN_LEDGER and bench.ledger.has(case, step) else case


def _write(bench: Bench, case: Case, step: str, seconds: float, failed: bool) -> None:
    """The row, from the step's row on the board and the spans of its trace."""
    spans = tracing.take(tracing.last_trace_id())
    if not failed and not _agent_worked(bench, case, step):
        return
    cost = 0.0 if failed else rows_of(bench.state, case)[step].cost_usd
    calls = trace_view.calls_by_prompt(spans)
    if step == "review":                    # the demand agent's own calls are in its own process
        calls.append({"agent": "demand_agent", "prompt": "", "hash": "", "model": "", "calls": 1,
                      "cost_usd": cost})
    ops.record(bench.state, {"route": ops.ROUTE_OF_STEP[step], "status": "failed" if failed else "done",
                             "cost_usd": cost, "error": failed, "trace": trace_view.view(spans),
                             "calls_by_prompt": calls}, seconds=seconds)


def _agent_worked(bench: Bench, case: Case, step: str) -> bool:
    """Whether the step ended with an agent's work. A review without a cost was made for another case, or
    never came. Without a ticket to write, the action agent has nothing to do."""
    row, now = rows_of(bench.state, case).get(step), store.read(bench.state, case.owner, case.id)
    if row is None or row.state != "done":
        return False
    if step == "review":
        return row.cost_usd > 0
    return step != "propose" or (now is not None and now.action is not None)
