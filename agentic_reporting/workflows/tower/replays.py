"""One press of the replay button: a past month of the sample data runs again, for whoever pressed.

    Replays(state, runs, months, limiter, budget).start("u:asha", None)     # the next month in turn

``months`` are the months in which something was outside its forecast range. They are read from the forecast
store, so a press never starts a run that has nothing to open.

**The turn.** Each owner's next month is remembered for one hour after their last press, so a new sitting
starts with the first month again (June 2013). The warm-up before a demo uses up no turn: the next press
replays the month that the warm-up replayed.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any

from agentic_reporting.core import switches
from agentic_reporting.core.day_budget import budget_from_env
from agentic_reporting.core.ratelimit import RateLimiter, open_limiter
from agentic_reporting.core.refusals import NotNow
from agentic_reporting.core.store.base import PutOptions, StateStore
from agentic_reporting.workflows.tower import caps
from agentic_reporting.workflows.tower.runs import Runs, Watch, runs_from_env
from agentic_reporting.workflows.tower.sighting import month_words
from agentic_reporting.workflows.tower.views import ReplayStarted

TURN_KIND, TURN_KEY = "tower_replay", "last"        # the month this owner replayed last
TURN_SECONDS = 3600                                 # then a new sitting begins, with the first month
_DOWNLOAD = threading.Lock()                        # two presses at once must not write the copy together


@dataclass(frozen=True)
class Replays:
    """Starts replay runs. ``months``: the months worth a replay, the oldest first."""
    state: StateStore
    runs: Runs
    months: Callable[[], list[str]]
    limiter: RateLimiter
    budget: Any
    paused: bool = False

    def start(self, owner: str, month: str | None, *, keeps_turn: bool = False) -> ReplayStarted:
        """Start one replay that belongs to ``owner``. No month: the one after their last.
        ``keeps_turn``: the next press gets the same month again (the warm-up). ``NotNow`` when there is
        nothing to open, ``LimitReached`` when a cap is used up."""
        chosen = self._chosen(owner, month)
        caps.check_on(self.paused)
        caps.check_rate(self.limiter, owner)
        caps.check_day(self.state, owner, self.budget)
        run = f"r-{uuid.uuid4().hex[:16]}"
        self.runs.watch(Watch(month=chosen, run=run, owner=owner))
        if not keeps_turn:
            self.state.put(owner, TURN_KIND, TURN_KEY, {"month": chosen},
                           PutOptions(expires_at=int(time.time()) + TURN_SECONDS))
        return ReplayStarted(run_id=run, month=chosen)

    def _chosen(self, owner: str, month: str | None) -> str:
        months = self.months()
        if month and month not in months:
            raise NotNow(f"In {month_words(month)} no sales were outside their forecast range, "
                         "so there is nothing to open.")
        if not months:
            raise NotNow("There is no month with sales outside their forecast range to replay.")
        if month:
            return month
        last = (self.state.get(owner, TURN_KIND, TURN_KEY) or {}).get("month", "")
        return next((later for later in months if later > last), months[0])


def replays_from_env() -> Replays:
    """The replays of this web service. ``NotNow`` where the tower is off."""
    runs = runs_from_env()
    return Replays(state=runs.state, runs=runs, months=_months_to_replay, limiter=open_limiter(),
                   budget=budget_from_env(), paused=not switches.product_is_on())


@cache
def _forecasts() -> Any:
    """The tower's own copy of the forecast store, opened once per process. The routes never touch the
    chat's app, so they do not use its copy."""
    from agentic_reporting.api.cloud_api import forecast_store_from_env
    return forecast_store_from_env(local="/tmp/tower/forecast_store.sqlite")


def _months_to_replay() -> list[str]:
    """The months worth a replay in the forecast store of this environment."""
    from agentic_reporting.workflows.tower.watch import changed_months
    from forecasting.store import open_ro
    files = _forecasts()
    with _DOWNLOAD:
        path = files.current() if files else None
    if path is None:
        return []
    forecasts = open_ro(path)
    try:
        return changed_months(forecasts)
    finally:
        forecasts.close()
