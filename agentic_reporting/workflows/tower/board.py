"""The live board of a case: what each step and each specialist does, written while they do it.

    log = Worklog(state, case)                  # the worker that does a step
    log.begin("review")
    log.end("review", Result("Verdict: keep."))
    board_of(case, rows_of(state, case))        # what the page gets

One item per case holds the rows, so the page's question each second is one small read. Only the worker
of the running step writes it. A step the case never needed has no row.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel

from agentic_reporting.core.store.base import MAX_LIMIT, PutOptions, StateStore
from agentic_reporting.workflows.tower.records import PATHS, Case, ClosedAs, Step
from agentic_reporting.workflows.tower.sighting import plain_line
from agentic_reporting.workflows.tower.store import expires_at
from agentic_reporting.workflows.tower.views import Board, BoardRow, RowState

KIND = "tower_board"
STEP_LABELS: dict[Step, str] = {
    "open": "Open the case", "investigate": "Investigate the change", "review": "Ask the demand agent",
    "propose": "Draft the ticket", "rules": "Check the rules", "wait_for_person": "Wait for a person",
    "act": "Open the ticket", "close": "Close the case"}
SPECIALIST_LABELS = {"sales": "Sales analyst", "forecast": "Forecast analyst",
                     "documents": "Document researcher", "relationships": "Relationship analyst"}
FOUND_NOTHING = "Found nothing about this part."
NO_REPORT = "The investigation ended before this one reported."
AGENT_STEPS: tuple[Step, ...] = ("review", "propose")        # the steps that one agent does alone
ENDINGS: dict[ClosedAs, str] = {
    "ticket_opened": "The ticket is open.", "no_action": "No ticket was needed.",
    "refused_by_rules": "A rule refused the ticket.", "rejected": "An approver said no.",
    "dismissed": "An approver said it is no real change.",
    "not_decided": "Nobody decided in time, or a newer replay took its place.",
    "stopped_by_limit": "A limit was reached before the agents started. Nothing is broken.",
    "failed": "A step failed, so the case stopped."}


class Row(BaseModel):
    """One stored row: what the page sees of it, and what it cost."""
    state: RowState = "running"
    started_at: AwareDatetime
    seconds: float | None = None
    found: str = ""
    cost_usd: float = 0.0


Rows = dict[str, Row]                   # by step ("review"), or by step and specialist ("investigate/sales")


@dataclass(frozen=True)
class Result:
    """How a step or a specialist ended: one plain line, and the dollars it spent."""
    found: str = ""
    cost_usd: float = 0.0
    state: RowState = "done"


class Worklog:
    """Writes the rows of one case. Specialists work on their own threads, so every write holds a lock."""

    def __init__(self, state: StateStore, case: Case,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.state, self.case, self.clock = state, case, clock
        self.rows = rows_of(state, case)
        self._lock = threading.Lock()

    def begin(self, step: Step, specialist: str = "") -> None:
        """This step, or this specialist, started. A second start keeps the first start time. A specialist
        that speaks after its step ended is not heard: its thread was given up."""
        with self._lock:
            if specialist and step in self.rows and self.rows[step].state != "running":
                return
            name, old = _name(step, specialist), self.rows.get(_name(step, specialist))
            if old is None or old.state != "running":
                self.rows[name] = Row(started_at=old.started_at if old and specialist else self.clock())
                self._write()

    def end(self, step: Step, result: Result, specialist: str = "") -> None:
        """This step, or this specialist, ended. No specialist is at work after its step."""
        with self._lock:
            name, now = _name(step, specialist), self.clock()
            began = self.rows[name].started_at if name in self.rows else now
            self.rows[name] = Row(state=result.state, started_at=began, found=result.found,
                                  seconds=round((now - began).total_seconds(), 1), cost_usd=result.cost_usd)
            if not specialist:
                self._stop_running(NO_REPORT, f"{step}/")
            self._write()

    def fail_running(self) -> None:
        """Mark what still runs as failed: its worker is gone."""
        with self._lock:
            self._stop_running("This step failed.")
            self._write()

    def _stop_running(self, why: str, within: str = "") -> None:
        """Every running row fails, or only the specialists ``within`` one step ("investigate/")."""
        for name, row in self.rows.items():
            if row.state == "running" and name.startswith(within):
                self.rows[name] = row.model_copy(update={"state": "failed", "found": why})

    def _write(self) -> None:
        body = {name: row.model_dump(mode="json") for name, row in self.rows.items()}
        options = PutOptions(expires_at=expires_at(self.case))
        self.state.put(self.case.owner, KIND, self.case.id, body, options)


def specialists_of(log: Worklog) -> Callable[[str, dict[str, Any]], None]:
    """The listener that turns the live state of an investigation into one row per specialist."""
    def listen(kind: str, wire: dict[str, Any]) -> None:
        if kind == "investigation":
            for specialist in SPECIALIST_LABELS:
                _follow(log, specialist, wire)
    return listen


def _follow(log: Worklog, specialist: str, wire: dict[str, Any]) -> None:
    """Bring the row of one specialist to where ``wire`` says it is, if it is not there yet. An error here
    is hidden (``core/progress.py``), so nothing in ``wire`` is taken for granted."""
    states = {task["status"] for task in wire.get("tasks", []) if task["agent"] == specialist}
    row = log.rows.get(_name("investigate", specialist))
    at_work = row is not None and row.state == "running"
    ended = states & {"done", "failed"} or (at_work and "skipped" in states)
    if "running" in states:
        log.begin("investigate", specialist)
    elif ended and (at_work or row is None):
        log.end("investigate", _result_of(log.case, specialist, states, wire), specialist)


def _result_of(case: Case, specialist: str, states: set[str], wire: dict[str, Any]) -> Result:
    """How a specialist ended: its first line, or that it found nothing. One good task is enough."""
    if "failed" in states and "done" not in states:
        return Result("Found nothing: it could not finish.", state="failed")
    lines = [line for finding in wire.get("findings", []) if finding["agent"] == specialist
             for line in finding.get("lines", [])]
    return Result(plain_line(case.series, case.month, lines[0]) if lines else FOUND_NOTHING)


def _name(step: Step, specialist: str = "") -> str:
    return f"{step}/{specialist}" if specialist else step


# --- reading ----------------------------------------------------------------------------------------

def rows_of(state: StateStore, case: Case) -> Rows:
    """The stored rows of one case; empty before its first step."""
    return _rows(state.get(case.owner, KIND, case.id) or {})


def rows_by_case(state: StateStore, owner: str) -> dict[str, Rows]:
    """The stored rows of the owner's cases, by case id."""
    found, after = {}, None
    while page := state.query(owner, KIND, limit=MAX_LIMIT, newest_first=False, after=after):
        found |= {case_id: _rows(body) for case_id, body in page}
        after = page[-1][0]
    return found


def _rows(body: dict[str, Any]) -> Rows:
    return {name: Row.model_validate(row) for name, row in body.items()}


def cost_of(rows: Rows) -> float:
    """What the models of one case cost so far."""
    return round(sum(row.cost_usd for row in rows.values()), 6)


def agents_at_work(rows: Rows) -> int:
    """How many agents work on this case now: specialists, the demand agent, the one that drafts."""
    agents = {_name("investigate", name) for name in SPECIALIST_LABELS} | set(AGENT_STEPS)
    return sum(name in agents and row.state == "running" for name, row in rows.items())


def board_of(case: Case, rows: Rows) -> Board:
    """The board in the order the work is done."""
    path, shown = PATHS[case.kind], []
    for step in path:
        row = _step_row(case, step, rows)
        if row is None:
            continue
        shown.append(row)
        if step == "investigate":
            shown += [_specialist_row(name, rows, row.state) for name in SPECIALIST_LABELS]
    return Board(case_id=case.id, status=case.status, cost_usd=cost_of(rows), rows=shown)


def _step_row(case: Case, step: Step, rows: Rows) -> BoardRow | None:
    """The row of one step, or None for a step the case skipped."""
    path, row = PATHS[case.kind], rows.get(step)
    if step == "close" and case.closed_as:
        return BoardRow(step=step, label=STEP_LABELS[step], state="done", found=ENDINGS[case.closed_as])
    if row is None:
        over = path.index(step) < path.index(case.status)
        return None if over else BoardRow(step=step, label=STEP_LABELS[step], state="waiting")
    if step == "wait_for_person" and (case.decision or case.status != step):
        row = _waited(case, row)
    return _shown(step, "", row)


def _waited(case: Case, row: Row) -> Row:
    """The wait is over: how, and after how long when a person decided."""
    decided = case.decision
    seconds = round((decided.at - row.started_at).total_seconds(), 1) if decided else None
    found = "An approver said yes." if case.said_yes else "An approver said no."
    if decided is None:
        found = ENDINGS["dismissed"] if case.closed_as == "dismissed" else "Nobody decided on the ticket."
    return row.model_copy(update={"state": "done", "seconds": seconds, "found": found})


def _specialist_row(specialist: str, rows: Rows, step_state: RowState) -> BoardRow:
    row = rows.get(_name("investigate", specialist))
    if row is not None:
        return _shown("investigate", specialist, row)
    over = step_state in ("done", "failed")
    return BoardRow(step="investigate", specialist=specialist, label=SPECIALIST_LABELS[specialist],
                    state="done" if over else "waiting", found="Was not asked this time." if over else "")


def _shown(step: Step, specialist: str, row: Row) -> BoardRow:
    label = SPECIALIST_LABELS[specialist] if specialist else STEP_LABELS[step]
    return BoardRow(step=step, specialist=specialist, label=label, **row.model_dump(exclude={"cost_usd"}))
