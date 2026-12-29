"""Cases in the state table (``core/store``): one item per case, under its owner.

    open_once(state, case)              # False: this case is there already
    save(state, case)                   # False: somebody moved the case further in the meantime
    owner_of(state, "C-1a2b3c4d5e")     # whose case it is, for a caller who knows only the id

A case only goes forward. Each item carries a ``rank`` that grows with every step and with every part the
case gains, and a write with a rank that is not higher is refused. So a slow worker cannot undo a decision
that a person took while it worked.

A replay case and all that belongs to it is deleted after 7 days. A live case stays.
"""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_reporting.core.store.base import MAX_LIMIT, PutOptions, StateStore
from agentic_reporting.workflows.tower.records import ORG, PATHS, Case

KIND = "tower_case"
OWNER_KIND = "tower_case_owner"         # case id -> its owner; every item under ``org``
RANK = "rank"
PARTS = ("finding", "review", "action", "rules", "decision", "ticket", "outcome")


def open_once(state: StateStore, case: Case) -> bool:
    """Write a new case. False when this case is there already: the first one is kept."""
    keep = PutOptions(create_only=True, expires_at=expires_at(case))
    state.put(ORG, OWNER_KIND, case.id, {"owner": case.owner}, keep)
    return state.put(case.owner, KIND, case.id, _item(case), keep)


def save(state: StateStore, case: Case) -> bool:
    """Write a case that moved or gained a part. False, and nothing is written, when the stored case is
    as far or further: read it again."""
    return state.put(case.owner, KIND, case.id, _item(case),
                     PutOptions(rising=RANK, expires_at=expires_at(case)))


def read(state: StateStore, owner: str, case_id: str) -> Case | None:
    """One case of ``owner``. An undecided one past ``closes_at`` reads as closed, ``not_decided``."""
    item = state.get(owner, KIND, case_id)
    return _case(item) if item else None


def cases_of(state: StateStore, owner: str) -> list[Case]:
    """The cases of ``owner``, newest first, read as ``read`` does. Cases of one run opened together:
    then the one with the biggest miss comes first."""
    items, after = [], None
    while page := state.query(owner, KIND, limit=MAX_LIMIT, newest_first=False, after=after):
        items += [_case(body) for _, body in page]
        after = page[-1][0]
    return sorted(items, key=newest_and_biggest, reverse=True)


def owner_of(state: StateStore, case_id: str) -> str | None:
    """Whose case this is, or None when there is no such case."""
    item = state.get(ORG, OWNER_KIND, case_id)
    return item["owner"] if item else None


def expires_at(case: Case) -> int | None:
    """When the items of this case may be deleted, in unix seconds; None for a live case: never."""
    return int(case.closes_at.timestamp()) if case.replay else None


def _item(case: Case) -> dict[str, object]:
    return {**case.body(), RANK: _rank(case)}


def _rank(case: Case) -> int:
    """How far the case is: its step first, then the parts it has."""
    path = PATHS[case.kind]
    parts = sum(bool(getattr(case, part)) for part in PARTS)
    ticket_closed = case.ticket is not None and case.ticket.status == "closed"
    return path.index(case.status) * (len(PARTS) + 2) + parts + ticket_closed


def _case(item: dict[str, object]) -> Case:
    case = Case.model_validate({name: value for name, value in item.items() if name != RANK})
    undecided = case.status != "close" and case.decision is None
    if undecided and datetime.now(UTC) >= case.closes_at:
        return case.changed(status="close", closed_as="not_decided")
    return case


def newest_and_biggest(case: Case) -> tuple[datetime, float]:
    """What a list of cases is sorted by, in reverse: when a case opened, then how big its miss was."""
    return case.opened_at, _size(case)


def _size(case: Case) -> float:
    """How big the miss was, in units. A source that stops early comes before every miss."""
    units = {fact.name: float(fact.value) for fact in case.facts if fact.unit == "units"}
    if case.kind == "data_gap":
        return float("inf")
    return abs(units["actual_units"] - units["forecast_units"])
