"""What a table of reviews holds and must do, whichever database is behind it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

TTL_DAYS = 90
DAY_TTL_DAYS = 3


class Conflict(Exception):
    """Opening refused by a claim: ``kind`` is message, open, cap or exists."""

    def __init__(self, kind: str, task_id: str | None = None) -> None:
        super().__init__(kind)
        self.kind, self.task_id = kind, task_id


class Stale(Exception):
    """The item changed since it was read: the write was not made."""


@dataclass(frozen=True)
class Row:
    """One stored task: its JSON, its state, and the version a write must still find."""
    task_id: str
    body: str
    state: str
    ver: int
    created: str
    ctx: str = ""
    lock: str | None = None
    updated: str = ""                # the last write, as ``stamp``; "" reads as the creation time


@dataclass(frozen=True)
class Entry:
    """One line of the index, for listing tasks newest first."""
    sk: str
    task_id: str
    state: str
    ctx: str
    updated: str


@dataclass(frozen=True)
class Claims:
    """What opening a review must claim, all or nothing."""
    message: str              # message_key(messageId)
    open: str                 # "<series_id>#<period>"
    day: str                  # YYYY-MM-DD, UTC
    cap: int


@dataclass(frozen=True)
class Takeover:
    """Opening a review over an older one of the same series and month. The open claim may
    then also be ``holder``'s. ``old`` set: that review still waits for a planner; it becomes
    ``body`` (CANCELED) in the same transaction, if its ``ver`` is still the one read."""
    holder: str
    old: Row | None = None
    body: str = ""
    updated: str = ""


class Table(Protocol):
    """What ``ReviewStore`` asks of a database: read one task, create or write one (each in one
    transaction, or not at all), say who holds a claim, and list the index, newest first."""

    def read(self, task_id: str) -> Row | None: ...
    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None: ...
    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None: ...
    def holder(self, kind: str, key: str) -> str | None: ...
    def index(self, now: float) -> list[Entry]: ...
