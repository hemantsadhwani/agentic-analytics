"""Cases in the state table (``core/store``): one item per case, under its owner."""

from __future__ import annotations

from agentic_reporting.core.store.base import StateStore
from agentic_reporting.workflows.tower.records import Case

KIND = "tower_case"


def open_once(state: StateStore, case: Case) -> bool:
    """Write a new case. False when this case is there already: the first one is kept."""
    raise NotImplementedError("built by stream BE1")


def save(state: StateStore, case: Case) -> None:
    """Write a case that changed."""
    raise NotImplementedError("built by stream BE1")


def read(state: StateStore, owner: str, case_id: str) -> Case | None:
    """One case of ``owner``. An undecided one past ``closes_at`` reads as closed, ``not_decided``."""
    raise NotImplementedError("built by stream BE1")


def cases_of(state: StateStore, owner: str) -> list[Case]:
    """The cases of ``owner``, newest first, read as ``read`` does."""
    raise NotImplementedError("built by stream BE1")
