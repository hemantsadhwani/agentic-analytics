"""Forecast reviews by the demand-planning agent, reached over A2A (ADR-0036, release 2).

    reviews = from_env()                     # None when DEMAND_ENABLED is not "1" (or not set up)
    reviews.find("total", "2013-06", viewer) # the newest review of that series and month, or None
    reviews.open(viewer, user_token, "total", "2013-06", investigation_id)
    reviews.decide(viewer, user_token, task_id, "approve", "comment")

The sales assistant asks; another team's agent decides. The Forecast check finds June 2013
outside its band; a signed-in person may ask the demand-planning agent, deployed separately at
its own address, to review that forecast. This package is the caller's side only:

* ``contract.py``  our own copy of the typed parts that cross the boundary (a test proves the
                   copy equals the agent's);
* ``client.py``    the A2A client: the pinned card, the two tokens, three calls;
* ``views.py``     a task as the page sees it (``ReviewView``), by code, ids turned to booleans;
* ``links.py``     our own record of each review, so finished ones cost no call.

**The switch.** ``DEMAND_ENABLED`` = "1" turns the feature on, if the five settings below are
set too. Anything else: the page shows no panel, the investigation adds no review target, and
nothing is called. Settings (Terraform sets them): ``DEMAND_AGENT_URL``, ``DEMAND_TOKEN_URL``,
``DEMAND_CLIENT_ID``, ``DEMAND_CLIENT_SECRET``, ``DEMAND_RESOURCE``.

**Who may sign is the agent's rule, not ours.** The agent checks the planner group and the
four-eyes rule on every decision. The view's ``can_sign`` only lets the page explain itself
before the click; a decision the agent refuses comes back as its own 403.

**Nothing from the agent reaches a model.** Its note and status text are shown to a person,
labelled as its words. No module here builds a provider or a prompt.

Thread safety: every method may run on any thread. The state stores are safe across threads
(SQLite opens a connection per call, DynamoDB's client is thread-safe, the memory store locks),
the token cache and the card check each hold a lock, and httpx's ``Client`` is thread-safe.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agentic_reporting import jsonlines
from agentic_reporting.demand_review.errors import (
    AgentNotFound,
    AgentRefused,
    AgentUnavailable,
    DailyLimit,
    NoSuchReview,
    NotAvailable,
)

if TYPE_CHECKING:
    from agentic_reporting.demand_review.client import DemandAgent
    from agentic_reporting.demand_review.views import ReviewView, Viewer

__all__ = ["AgentNotFound", "AgentRefused", "AgentUnavailable", "DailyLimit", "NoSuchReview",
           "NotAvailable", "Reviews", "enabled", "from_env", "health", "review_target"]

SETTINGS = ("DEMAND_AGENT_URL", "DEMAND_TOKEN_URL", "DEMAND_CLIENT_ID", "DEMAND_CLIENT_SECRET",
            "DEMAND_RESOURCE")
DAILY_PER_USER = 10              # reviews one person may open a day through the sales assistant
COUNT_KIND = "demand_reviews"    # the per-user daily counter
RECENT = 10
MAX_TARGET_MONTHS = 3


def switched_on() -> bool:
    return os.environ.get("DEMAND_ENABLED", "").strip() == "1"


def enabled() -> bool:
    """The feature is on in this process: the switch is "1" and every setting is present."""
    return switched_on() and all(os.environ.get(k, "").strip() for k in SETTINGS)


def agent_host() -> str:
    """The agent's host name, for health (never the path, never a secret)."""
    return urlsplit(os.environ.get("DEMAND_AGENT_URL", "").strip()).hostname or ""


def review_target(evidence: Any) -> dict[str, Any] | None:
    """What the Forecast check offers for review: the series and the months outside the band
    (at most 3), from its own evidence. None unless the feature is on and the evidence says
    ``outside``. Called by ``investigate/agents.forecast``; it never changes the finding's
    lines, numbers or check."""
    if not enabled() or getattr(evidence, "status", None) != "outside" or not evidence.series:
        return None
    months = sorted(r.period for r in evidence.rows if r.inside is False)[:MAX_TARGET_MONTHS]
    return {"series_id": evidence.series, "periods": months} if months else None


def log(event: str, **fields: Any) -> None:
    """One JSON line. ``trace_id`` and ``task_id`` are named as the demand agent names them in
    its own lines, so one log query on ``trace_id`` joins both agents. Callers pass ids, states
    and codes only: never a token, a user id, the
    agent's note or its status text."""
    jsonlines.emit({"at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "event": f"demand_review_{event}", **fields})


class Reviews:
    """The service's one entry point. ``agent`` is a ``client.DemandAgent``; ``store`` the
    state store (``links.Links`` writes there)."""

    def __init__(self, agent: DemandAgent, store: Any, clock: Callable[[], float] = time.time,
                 per_user_day: int = DAILY_PER_USER) -> None:
        from agentic_reporting.demand_review.links import Links
        self.agent, self.store, self.clock = agent, store, clock
        self.links = Links(store, clock)
        self.per_user_day = per_user_day

    # --- availability ---------------------------------------------------------------------------

    def available(self) -> bool:
        """The card passed its pin (checked once; a failure is re-checked after a minute)."""
        try:
            self.agent.card()
            return True
        except AgentUnavailable as e:
            log("card_failed", reason=str(e))
            return False

    def health(self) -> dict[str, Any]:
        return {"enabled": True, "agent": self.agent.host, "card_ok": self.agent.card_ok}

    def _info(self, task_id: str) -> Any:
        from agentic_reporting.demand_review.views import AgentInfo
        return AgentInfo(name=self.agent.name or "demand-planning-agent",
                         card_url=self.agent.card_url, task_id=task_id)

    # --- reading ---------------------------------------------------------------------------------

    def _build(self, task: dict[str, Any], *, series_id: str, period: str, trace_id: str) -> Any:
        from agentic_reporting.demand_review.views import view_from_task
        return view_from_task(task, series_id=series_id, period=period, trace_id=trace_id,
                              agent=self._info(task["id"]), now=self.clock())

    def _refresh(self, rec: dict[str, Any], follow: bool = True) -> dict[str, Any]:
        """The record, read again from the agent if it is open and more than 2 s old. If the
        agent cannot be reached, the last view stands (it says when it was read)."""
        if rec.get("moved_to"):
            moved = self.links.get(rec["moved_to"])
            return self._refresh(moved, follow=False) if moved else rec
        if self.links.fresh(rec):
            return rec
        try:
            task = self.agent.get(rec["task_id"])
        except (AgentUnavailable, AgentRefused, AgentNotFound) as e:
            log("refresh_failed", task_id=rec["task_id"], trace_id=rec.get("trace_id"),
                reason=type(e).__name__)
            return rec
        view, who = self._build(task, series_id=rec["series_id"], period=rec["period"],
                                trace_id=rec["trace_id"])
        if follow and (other := self._duplicate_of(task)) and other != rec["task_id"]:
            target = self._adopt(other, rec["series_id"], rec["period"], rec["trace_id"],
                                 rec.get("investigation_id"))
            if target is not None:
                self.links.moved(rec, other)
                return target
        if view.state != rec.get("state"):
            log("state", task_id=rec["task_id"], trace_id=rec["trace_id"], state=view.state)
        return self.links.save(task_id=rec["task_id"], series_id=rec["series_id"],
                               period=rec["period"], trace_id=rec["trace_id"],
                               investigation_id=rec.get("investigation_id"), view=view, who=who,
                               old=rec)

    @staticmethod
    def _duplicate_of(task: dict[str, Any]) -> str | None:
        """The review a ``duplicate`` refusal points to, if this task is one."""
        from agentic_reporting.demand_review.client import TASK_ID
        from agentic_reporting.demand_review.views import STATES, read_refusal
        if STATES.get(task["status"]["state"]) != "rejected":
            return None
        refusal, _ = read_refusal(task)
        if refusal is None or refusal.code != "duplicate" or not refusal.review_id:
            return None
        return refusal.review_id if TASK_ID.fullmatch(refusal.review_id) else None

    def _adopt(self, task_id: str, series_id: str, period: str, trace_id: str,
               investigation_id: str | None) -> dict[str, Any] | None:
        """Take the review a duplicate refusal named as ours: our record if we have one, else
        read it from the agent and record it."""
        known = self.links.get(task_id)
        if known is not None:              # the record exists: point the series-month at it
            from agentic_reporting.demand_review.links import view_of, who_of
            return self.links.save(task_id=task_id, series_id=known["series_id"],
                                   period=known["period"], trace_id=known["trace_id"],
                                   investigation_id=known.get("investigation_id"),
                                   view=view_of(known), who=who_of(known), old=known, point=True)
        try:
            task = self.agent.get(task_id)
        except (AgentUnavailable, AgentRefused, AgentNotFound) as e:
            log("follow_failed", task_id=task_id, reason=type(e).__name__)
            return None
        view, who = self._build(task, series_id=series_id, period=period, trace_id=trace_id)
        log("followed_duplicate", task_id=task_id, trace_id=trace_id, state=view.state)
        return self.links.save(task_id=task_id, series_id=series_id, period=period,
                               trace_id=trace_id, investigation_id=investigation_id, view=view,
                               who=who, point=True)

    def _show(self, rec: dict[str, Any], viewer: Viewer) -> ReviewView:
        from agentic_reporting.demand_review.links import view_of, who_of
        from agentic_reporting.demand_review.views import for_viewer
        return for_viewer(view_of(rec), who_of(rec), viewer)

    def find(self, series_id: str, period: str, viewer: Viewer) -> ReviewView | None:
        rec = self.links.find(series_id, period)
        return self._show(self._refresh(rec), viewer) if rec else None

    def one(self, task_id: str, viewer: Viewer) -> ReviewView:
        rec = self.links.get(task_id)
        if rec is None:
            raise NoSuchReview(task_id)
        return self._show(self._refresh(rec), viewer)

    def recent(self, viewer: Viewer, n: int = RECENT) -> list[ReviewView]:
        """The newest reviews, from the records only: no call to the agent."""
        return [self._show(r, viewer) for r in self.links.recent(n)]

    # --- acting for a person -------------------------------------------------------------------

    def _count(self, user_id: str) -> bool:
        now = self.clock()
        day = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
        expires = int((math.floor(now / 86400) + 3) * 86400)
        return self.store.add(f"u:{user_id}", COUNT_KIND, day, {"opened": 1},
                              limits={"opened": self.per_user_day}, expires_at=expires) is not None

    def open(self, viewer: Viewer, user_token: str, series_id: str, period: str,
             investigation_id: str | None = None, again: bool = False) -> ReviewView:
        """Ask the agent to review one series and month. An open or finished review of the same
        series and month that we already know is returned as it is (refusals aside: a refused
        or failed one may be asked again).

        ``again``: the person pressed "Run again". Then only a review that is still running
        (after a fresh read from the agent) is returned as it is; for one that waits or is
        completed the agent is asked anew. What a new request does to the older review is the
        agent's rule, not ours (it replaces one that still waits).

        ``user_token`` goes into one request header and nowhere else."""
        import uuid

        from agentic_reporting.demand_review.contract import ReviewRequest
        if viewer.user_id is None:
            raise NotAvailable("a review is opened for a signed-in person")
        if not self.available():
            raise NotAvailable("the demand agent is not available")
        known = self.links.find(series_id, period)
        if known is not None and known.get("state") not in ("rejected", "failed", "canceled"):
            known = self._refresh(known)
            if not again or known.get("state") not in ("input_required", "completed"):
                return self._show(known, viewer)
        if not self._count(viewer.user_id):
            raise DailyLimit(self.per_user_day)
        from agentic_reporting import tracing
        with tracing.trace("sales-assistant", tags=["demand-review"],
                           metadata={"action": "open_review", "series": series_id,
                                     "period": period, "investigation": investigation_id}):
            # With tracing on, the review's trace id IS the trace: the id in the request body,
            # in both agents' log lines and on every span is one value. Off: a random id.
            trace = tracing.trace_id() or uuid.uuid4().hex
            request = ReviewRequest(series_id=series_id, period=period, trace_id=trace,
                                    investigation_id=investigation_id)
            task = self.agent.send(request, user_token)
            view, who = self._build(task, series_id=series_id, period=period, trace_id=trace)
            tracing.annotate(task=task["id"], state=view.state)
        log("opened", task_id=task["id"], trace_id=trace, state=view.state,
            investigation=investigation_id)
        if (other := self._duplicate_of(task)) is not None:
            rec = self._adopt(other, series_id, period, trace, investigation_id)
            if rec is not None:
                return self._show(rec, viewer)
        # A refusal of a "Run again" (a full day, say) leaves the older review as it was: the
        # month keeps pointing to it, so the page and a later plain ask still find it.
        alive = known is not None and known.get("state") in ("input_required", "completed")
        kept = alive and view.state == "rejected"
        rec = self.links.save(task_id=task["id"], series_id=series_id, period=period,
                              trace_id=trace, investigation_id=investigation_id, view=view,
                              who=who, point=True, keep_pointer=kept)
        if (not kept and known is not None and known.get("state") == "input_required"
                and known.get("task_id") != task["id"]):
            # The agent replaced the review that waited (it canceled it). Read it once more,
            # so our record of it says so too: the list of recent reviews reads records only.
            self._refresh({**known, "checked_at": 0}, follow=False)
        return self._show(rec, viewer)

    def decide(self, viewer: Viewer, user_token: str, task_id: str, decision: str,
               comment: str = "") -> ReviewView:
        """Deliver a planner's decision. The agent checks who may sign; a refusal comes back
        as ``AgentRefused`` (403 with its code, or 400 ``finished``)."""
        from agentic_reporting.demand_review.contract import PlannerDecision
        rec = self.links.get(task_id)
        if rec is None or rec.get("moved_to"):
            raise NoSuchReview(task_id)
        if not self.available():
            raise NotAvailable("the demand agent is not available")
        from agentic_reporting import tracing
        part = PlannerDecision(decision=decision, comment=comment)
        try:
            # A sign-off comes minutes later, in its own request: its own trace, which names
            # the task and the trace of the review it decides.
            with tracing.trace("sales-assistant", tags=["demand-review"],
                               metadata={"action": "sign_review", "task": task_id,
                                         "decision": decision,
                                         "review_trace_id": rec.get("trace_id")}):
                task = self.agent.decide(task_id, part, user_token)
        except AgentRefused as e:
            log("decision_refused", task_id=task_id, trace_id=rec.get("trace_id"), code=e.code)
            if e.code == "finished":
                self.links.stale(rec)
            raise
        view, who = self._build(task, series_id=rec["series_id"], period=rec["period"],
                                trace_id=rec["trace_id"])
        log("decided", task_id=task_id, trace_id=rec["trace_id"], state=view.state, decision=decision)
        rec = self.links.save(task_id=task_id, series_id=rec["series_id"], period=rec["period"],
                              trace_id=rec["trace_id"], investigation_id=rec.get("investigation_id"),
                              view=view, who=who, old=rec)
        if view.state not in ("completed", "rejected", "failed", "canceled"):
            self.links.stale(rec)                 # the next read asks the agent again
        return self._show(rec, viewer)


# --- the process-wide instance ----------------------------------------------------------------

_LOCK = threading.Lock()
_REVIEWS: Reviews | None = None


def _store() -> Any:
    """Where the records go: the state table in the cloud (``STATE_TABLE``), else
    ``STATE_STORE`` if set, else memory (a local run: records last as long as the process)."""
    from agentic_reporting.store import open_store
    if os.environ.get("STATE_TABLE"):
        return open_store(f"dynamodb://{os.environ['STATE_TABLE']}")
    if os.environ.get("STATE_STORE"):
        return open_store()
    return open_store("memory://")


def from_env() -> Reviews | None:
    """The process's ``Reviews``, built on first use; None when the feature is off here."""
    global _REVIEWS
    if not enabled():
        return None
    with _LOCK:
        if _REVIEWS is None:
            import httpx

            from agentic_reporting.demand_review.client import TIMEOUT, ClientCredentials, DemandAgent
            e = os.environ
            http = httpx.Client(timeout=TIMEOUT, follow_redirects=False)
            tokens = ClientCredentials(e["DEMAND_TOKEN_URL"].strip(), e["DEMAND_CLIENT_ID"].strip(),
                                       e["DEMAND_CLIENT_SECRET"].strip(), e["DEMAND_RESOURCE"].strip(),
                                       http)
            _REVIEWS = Reviews(DemandAgent(e["DEMAND_AGENT_URL"].strip(), tokens, http), _store())
        return _REVIEWS


def health(reviews: Reviews | None) -> dict[str, Any]:
    """``/api/health``'s ``demand``: on or off, the agent's host, whether its card passed
    (None until first use: health itself never calls the agent)."""
    if reviews is None:
        return {"enabled": False, "agent": agent_host(), "card_ok": None}
    return reviews.health()
