"""How much the signed-in chat may be used: per person, and for everybody signed in together.

* per person: questions a minute, then questions and dollars per UTC day;
* together (``team_calls_per_day``, ``team_usd_per_day``): one shared count for the day. Anybody with
  a Google account can sign in, so a limit per person alone is no limit on the bill. Unset: off
  (a laptop). The cloud sets both (``web.tf``).

The person's own limit is checked first. So somebody who keeps asking past their own limit cannot
use up the shared one. Each check is one conditional write, so parallel questions cannot pass a
question limit. A dollar limit can be passed by the questions already being answered.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.store.base import ORG, AddOptions

KIND = "budget"


@dataclass(frozen=True)
class Limits:
    """The limits. Env overrides: CHAT_RATE_PER_MIN, CHAT_DAILY_CALLS, CHAT_DAILY_USD,
    CHAT_TEAM_DAILY_CALLS, CHAT_TEAM_DAILY_USD (the last two: unset = no shared limit)."""
    per_minute: int = 20
    calls_per_day: int = 200
    usd_per_day: float = 0.50
    team_calls_per_day: int | None = None
    team_usd_per_day: float | None = None

    @classmethod
    def from_env(cls) -> Limits:
        e = os.environ
        team_calls, team_usd = e.get("CHAT_TEAM_DAILY_CALLS"), e.get("CHAT_TEAM_DAILY_USD")
        return cls(int(e.get("CHAT_RATE_PER_MIN", cls.per_minute)),
                   int(e.get("CHAT_DAILY_CALLS", cls.calls_per_day)),
                   float(e.get("CHAT_DAILY_USD", cls.usd_per_day)),
                   int(team_calls) if team_calls else None, float(team_usd) if team_usd else None)

    def team(self) -> dict[str, float]:
        """The shared limits that are set, by counter name."""
        both = {"calls": self.team_calls_per_day, "usd": self.team_usd_per_day}
        return {name: limit for name, limit in both.items() if limit is not None}


def _day(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds")[:10]


def _midnight(now: float) -> int:
    return (math.floor(now / 86400) + 1) * 86400


def _count_question(store: Any, owner: str, limits: dict[str, float], now: float) -> bool:
    """Count one question for ``owner`` today; False if one of its limits is reached."""
    options = AddOptions(limits=limits, expires_at=_midnight(now) + 2 * 86400)
    return store.add(owner, KIND, _day(now), {"calls": 1}, options) is not None


def check_limits(owner: str, deps: Any, now: float) -> str | None:
    """None if the turn may go ahead (and one call is counted), else why not, in words."""
    lim = deps.limits
    ok, wait = deps.limiter.allow(owner, "chat", lim.per_minute, 60)
    if not ok:
        return (f"You have asked {lim.per_minute} questions in the last minute, the most I "
                f"take. Try again in {wait} seconds.")
    left = int(_midnight(now) - now)
    when = f"at 00:00 UTC, in {left // 3600} h {left % 3600 // 60} min"
    if not _count_question(deps.store, owner, {"calls": lim.calls_per_day, "usd": lim.usd_per_day}, now):
        spent = deps.store.get(owner, KIND, _day(now)) or {}
        if spent.get("calls", 0) >= lim.calls_per_day:
            return f"You have reached today's limit of {lim.calls_per_day} questions. It resets {when}."
        return f"You have reached today's spending limit of ${lim.usd_per_day:.2f}. It resets {when}."
    if lim.team() and not _count_question(deps.store, ORG, lim.team(), now):
        return f"Today's budget for all signed-in users together is used up. It resets {when}."
    return None


def charge(owner: str, deps: Any, now: float, usd: float) -> None:
    """Add what an answer cost to the person's day, and to everybody's when that is limited."""
    if usd <= 0:
        return
    for who in (owner, ORG) if deps.limits.team() else (owner,):
        deps.store.add(who, KIND, _day(now), {"usd": float(usd)})
