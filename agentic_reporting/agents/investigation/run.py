"""One investigation's context (``Run``) and its live state (``Board``).

``Run`` holds what every node and every agent needs: the scope and periods code resolved, the
totals, the playbook, the meter, the providers (each one metered). It is built on the request
thread before the graph starts and is read-only after that, except ``board``.

``Board`` is the live state the page draws: tasks with their status and steps, findings, data
notes, what did not finish. Agents on worker threads post to it under one lock; ``publish``
sends the whole state as one ``WireInvestigation`` dump (``progress.update``), only when a
stream is listening. A task closed by its time limit ignores anything posted after.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.limits import Meter
from agentic_reporting.agents.investigation.plan import Completeness, Cut, PeriodPair, Scope
from agentic_reporting.agents.investigation.playbook import Playbook
from agentic_reporting.agents.investigation.tasks import Found, Task
from agentic_reporting.agents.investigation.wire import WireInvestigation
from agentic_reporting.core import progress

SAME_STATE_SKIPS = ("ms", "cost_usd")     # change on every dump: not a reason to send one again


@dataclass
class Gap:
    """One source missing from part of one period (code, from the per-source dates)."""
    source: str
    period: str                 # "a" | "b"
    missing_days: int
    period_days: int
    last: str | None = None     # the source's last date, when the gap is at the end
    first: str | None = None    # its first date, when the gap is at the start

    @property
    def share(self) -> float:
        return self.missing_days / self.period_days if self.period_days else 0.0


@dataclass
class Run:
    id: str
    question: str
    db: Path
    scope: Scope
    periods: PeriodPair
    completeness: Completeness
    total: Cut                          # the scope's total in both periods (no split)
    pb: Playbook
    meter: Meter
    planner: Any                        # Metered: planner, analyst, follow-up and writer
    board: Board
    docs: Any = None                    # chat.Documents with a metered provider, or None
    forecasts: Any = None               # forecast_chat.Forecasts (or a store path), or None
    graph: Any = None                   # graph_chat.Graph with metered providers, or None
    like: Cut | None = None             # like-for-like total when a gap is material
    gaps: list[Gap] = field(default_factory=list)
    named_cuts: list[str] = field(default_factory=list)
    understood: list[str] = field(default_factory=list)
    anchor: str | None = None
    owner: str = "org"
    next_id: int = 0
    retried: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)     # plan and follow-up notes (record)
    record: dict[str, Any] = field(default_factory=dict)
    measured: dict[Any, str] = field(default_factory=dict)   # what ran -> the task that ran it
    _measured_lock: Any = field(default_factory=threading.Lock, repr=False)
    # round 1's minimum (planner.round1_minimum): its task, its cuts, its findings, and an event
    # set when it ends, so the analyst's drill-downs choose among ALL round-1 cuts
    planner_mode: str = "always"                         # code_first.MODES
    kept_cuts: list[str] = field(default_factory=list)   # the scan's splits that are always shown
    minimum_task: str | None = None
    minimum_cuts: list[str] = field(default_factory=list)
    minimum_found: list[Found] = field(default_factory=list)
    minimum_done: Any = field(default_factory=threading.Event, repr=False)

    @property
    def caps(self) -> Any:
        return self.meter.caps

    def new_id(self) -> str:
        self.next_id += 1
        return f"t{self.next_id}"

    def claim(self, key: Any, task_id: str) -> bool:
        """Nothing measured twice: True when ``key`` (a cut: dimension and inside which member;
        the scope's filters are the run's) is new, or was claimed by this same task (a retry)."""
        with self._measured_lock:
            owner = self.measured.setdefault(key, task_id)
            return owner == task_id

    def material_gaps(self) -> list[Gap]:
        return [g for g in self.gaps if g.share >= self.pb.rules.data_gap.material_share]


class Board:
    """The run so far, as the page draws it. Thread-safe."""

    def __init__(self, inv_id: str, question: str) -> None:
        self._lock = threading.RLock()
        self.id, self.question = inv_id, question
        self.status = "planning"
        self.plan_source = "planner"
        self.plan_note = ""
        self.understood: list[str] = []
        self.tasks: dict[str, Task] = {}
        self.found: dict[str, list[Found]] = {}       # task id -> its findings (latest attempt)
        self.data_notes: list[str] = []
        self.unfinished: list[str] = []
        self.closed: set[str] = set()
        self.final: WireInvestigation | None = None     # the last state sent; the answer reuses it
        self._last_sent: dict[str, Any] | None = None   # the last published dump, minus SAME_STATE_SKIPS

    # --- tasks ---------------------------------------------------------------------------
    def add(self, tasks: list[Task]) -> None:
        with self._lock:
            for t in tasks:
                self.tasks[t.id] = t

    def start(self, t: Task) -> None:
        with self._lock:
            self.closed.discard(t.id)
            t.status, t.ms = "running", None
            t.steps.clear()
            self.found.pop(t.id, None)

    def step(self, t: Task, text: str) -> None:
        with self._lock:
            if t.id not in self.closed:
                t.steps.append(text)

    def finish(self, t: Task, status: str, ms: int, note: str, found: list[Found]) -> None:
        with self._lock:
            self.closed.add(t.id)
            t.status, t.ms, t.note = status, ms, note
            self.found[t.id] = list(found)

    def unfinished_add(self, text: str) -> None:
        with self._lock:
            if text not in self.unfinished:
                self.unfinished.append(text)

    def findings(self) -> list[Found]:
        with self._lock:
            return [f for tid in self.tasks for f in self.found.get(tid, [])]

    # --- the wire --------------------------------------------------------------------------
    def wire(self, meter: Meter | None = None) -> WireInvestigation:
        with self._lock:
            m = meter.to_dict() if meter is not None else {}
            return WireInvestigation(
                id=self.id, status=self.status, question=self.question,  # type: ignore[arg-type]
                understood=list(self.understood), plan_source=self.plan_source,  # type: ignore[arg-type]
                plan_note=self.plan_note,
                tasks=[t.wire() for t in self.tasks.values()],
                findings=[f.wire.model_copy(deep=True) for f in self.findings()],
                data_notes=list(self.data_notes), unfinished=list(self.unfinished),
                model_calls=int(m.get("model_calls", 0)),
                cost_usd=round(float(m.get("cost_usd", 0.0)), 6), ms=int(m.get("ms", 0)))

    def publish(self, meter: Meter | None = None, wire: WireInvestigation | None = None) -> None:
        """Send the whole state to the stream, if one is listening. A state equal to the last
        one sent (apart from the running time and cost, ``SAME_STATE_SKIPS``) is not sent again;
        the final state (``wire`` given: the answer's own) is always sent. Built and sent under
        the lock, so states from parallel tasks reach the stream in the order they were built."""
        if not progress.wants_updates():
            return
        with self._lock:
            dump = (wire or self.wire(meter)).model_dump()
            same = {k: v for k, v in dump.items() if k not in SAME_STATE_SKIPS}
            if wire is None and same == self._last_sent:
                return
            self._last_sent = same
            progress.update("investigation", dump)
