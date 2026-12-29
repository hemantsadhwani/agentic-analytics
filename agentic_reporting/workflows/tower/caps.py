"""What the tower may spend in a day, and how often a replay may start. A refusal is one plain sentence.

* visitors together: $0.20 a day; each signed-in person: $0.20 a day of their own;
* everybody together, with the chat and the reports: the product's one daily cap (``core/day_budget``);
* at most 3 replays a minute from one person, and from all visitors together. The dollars of a replay are
  counted when its models have answered, so without this many replays could start under one cap.

The demand agent has its own cap of reviews a day; what it spends is not in these books.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation.long.ledger import DayBook
from agentic_reporting.core.day_budget import today
from agentic_reporting.core.ratelimit import RateLimiter
from agentic_reporting.core.refusals import LimitReached
from agentic_reporting.core.store.base import ORG, StateStore
from agentic_reporting.workflows.tower.records import VISITOR

USD_A_DAY = 0.20                        # for each book: a person's own, and the one all visitors share
PER_MINUTE = 3
AGAIN = "They start again at 00:00 UTC."
REPLAYS, LIVE = "tower_replays", "tower_live"       # the day's dollars of replays, and of live cases


def book_of(owner: str) -> DayBook:
    """Whose day pays for the cases of ``owner``. Live cases have their own book. A signed-in person pays
    for their own replays, and all visitors share one book."""
    if owner == ORG:
        return DayBook(ORG, LIVE)
    return DayBook(ORG if owner.startswith(VISITOR) else owner, REPLAYS)


def check_on(paused: bool) -> None:
    """Refuse while the owner has switched the product off."""
    if paused:
        raise LimitReached("The product is switched off for now.")


def check_rate(limiter: RateLimiter, owner: str) -> None:
    """Refuse a fourth replay in one minute."""
    allowed, wait = limiter.allow(book_of(owner).owner, "tower_replay", PER_MINUTE, 60)
    if not allowed:
        raise LimitReached(f"{PER_MINUTE} replays started in the last minute. Try again in {wait} seconds.")


def check_day(state: StateStore, owner: str, budget: Any) -> None:
    """Refuse when the day of ``owner``, or everybody's day, is used up. A live case has no
    cap of its own: there are at most five in a month."""
    if budget is not None and not budget.under_cap():
        raise LimitReached(f"Today's budget for everybody together is used up. {AGAIN}")
    book = book_of(owner)
    if book.kind != LIVE and _spent(state, book) >= USD_A_DAY:
        whose = "Today's replays for visitors" if book.owner == ORG else "Your replays for today"
        raise LimitReached(f"{whose} are used up. {AGAIN}")


def _spent(state: StateStore, book: DayBook) -> float:
    return float((state.get(book.owner, book.kind, today()) or {}).get("usd", 0.0))
