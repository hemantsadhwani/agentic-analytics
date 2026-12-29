"""The sales assistant's own record of each forecast review it knows (ADR-0036).

    links = Links(store)
    rec = links.find("total", "2013-06")      # the newest review of that series and month
    rec = links.get(task_id)
    links.recent(10)                          # newest first, from the records only

One item per review in the state store (ADR-0020): owner ``org`` (the same shared owner the
public investigation records use: a review is about the company's forecast, not one person's
chat), kind ``demand_review``, key the A2A task id, kept 90 days (the investigation records'
TTL). A second small item, kind ``demand_review_at``, key ``<period>|<series id>``, points to
the newest review of that series and month, so the page can ask "is there a review of June
2013 for the total?" with one read.

The record holds: the task id, series, month, trace id, investigation id, the last state seen,
the last viewer-neutral view (``views.ReviewView`` with every viewer flag false), the user ids
behind it (who asked, who signed: server side only, never sent to a browser), and timestamps.
It never holds a token of any kind.

**Freshness.** A finished review (completed, rejected, failed, canceled) cannot change, so it
is served from the record with no call to the agent. An open one is read from the agent again
only when the record is more than ``REFRESH_S`` seconds old: however many people watch a
review, the agent sees at most one read every 2 seconds per process.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.core.demand_review.views import FINISHED, Link, ReviewView, Who
from agentic_reporting.core.identity import ORG
from agentic_reporting.core.store.base import PutOptions

KIND = "demand_review"
AT_KIND = "demand_review_at"
TTL_DAYS = 90
REFRESH_S = 2.0
SCAN = 200                       # records read to find the newest (the store's query cap)


def iso(t: float) -> str:
    """Unix seconds as "2026-12-29T10:30:00Z"."""
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def at_key(series_id: str, period: str) -> str:
    return f"{period}|{series_id}"


class Links:
    def __init__(self, store: Any, clock: Callable[[], float] = time.time) -> None:
        self.store, self.clock = store, clock

    def _kept(self) -> PutOptions:
        """Written to be kept ``TTL_DAYS`` from now."""
        return PutOptions(expires_at=int(self.clock()) + TTL_DAYS * 86400)

    def get(self, task_id: str) -> dict[str, Any] | None:
        try:
            return self.store.get(ORG, KIND, task_id)
        except ValueError:                   # not a usable key: no such record
            return None

    def find(self, series_id: str, period: str) -> dict[str, Any] | None:
        try:
            ptr = self.store.get(ORG, AT_KIND, at_key(series_id, period))
        except ValueError:
            return None
        return self.get(ptr["task_id"]) if ptr and isinstance(ptr.get("task_id"), str) else None

    def recent(self, n: int = 10) -> list[dict[str, Any]]:
        items = [b for _, b in self.store.query(ORG, KIND, limit=SCAN) if not b.get("moved_to")]
        items.sort(key=lambda b: str(b.get("created_at", "")), reverse=True)
        return items[:n]

    def save(self, link: Link, view: ReviewView, who: Who,
             old: dict[str, Any] | None = None) -> dict[str, Any]:
        """Write (or rewrite) one record; ``old`` is the record it replaces. The series-month
        item still points where it did: ``point`` moves it."""
        now = self.clock()
        rec = {"task_id": link.task_id, "series_id": link.series_id, "period": link.period,
               "trace_id": link.trace_id, "investigation_id": link.investigation_id,
               "state": view.state, "view": view.model_dump(mode="json"),
               "requested_by": who.requested_by, "signed_by": who.signed_by,
               "created_at": (old or {}).get("created_at") or iso(now), "updated_at": iso(now),
               "checked_at": now}
        self.store.put(ORG, KIND, link.task_id, rec, self._kept())
        return rec

    def point(self, link: Link) -> None:
        """Make this review the one its series-month item points to: the newest we asked for.
        Not after a refused "Run again": that must not hide the review that still waits or is
        completed (the agent left it as it was)."""
        self.store.put(ORG, AT_KIND, at_key(link.series_id, link.period), {"task_id": link.task_id},
                       self._kept())

    def moved(self, rec: dict[str, Any], to: str) -> None:
        """A review that turned out to be a duplicate: it now points to the one that exists."""
        self.store.put(ORG, KIND, rec["task_id"], {**rec, "moved_to": to}, self._kept())

    def stale(self, rec: dict[str, Any]) -> None:
        """Make the next read go to the agent (after a decision was delivered)."""
        self.store.put(ORG, KIND, rec["task_id"], {**rec, "checked_at": 0}, self._kept())

    def fresh(self, rec: dict[str, Any]) -> bool:
        """True when the record may be served without asking the agent."""
        if rec.get("state") in FINISHED:
            return True
        return self.clock() - float(rec.get("checked_at") or 0) < REFRESH_S


def view_of(rec: dict[str, Any]) -> ReviewView:
    return ReviewView.model_validate(rec["view"])


def who_of(rec: dict[str, Any]) -> Who:
    return Who(requested_by=rec.get("requested_by"), signed_by=rec.get("signed_by"))


def link_of(rec: dict[str, Any]) -> Link:
    """Our side of the review a record holds."""
    return Link(task_id=rec["task_id"], series_id=rec["series_id"], period=rec["period"],
                trace_id=rec["trace_id"], investigation_id=rec.get("investigation_id"))
