"""Keeping and counting feedback. The record itself is ``feedback_record.py`` (ADR-0056).

    feedback.record(Feedback(...))                     # a case was approved, a check failed, ...
    feedback.thumb("thumb_up", subject, caller.owner)  # from the page
    feedback.week_counts()                             # the Quality page

Three items per signal in the state table, all under ``org`` and all gone after ``KEEP_DAYS``:

* kind ``feedback``, key = the record's id: written once, so the same id twice is kept once;
* kind ``feedback_day``, key = ``<day>.<id>``: what the nightly file is made of (``feedback_export.py``);
* kind ``feedback_week``, key = ``<monday>.<agent>.<signal>.<reason>``: a counter.

``record`` and ``note`` never raise. The approval, the answer or the report they are about has happened,
and a lost signal must not undo it. A lost one leaves the log line ``feedback_lost``. ``thumb`` does
raise: there the signal is all the person asked for.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

from agentic_reporting.core import jsonlines, ops
from agentic_reporting.core.feedback_record import Feedback, Signal, Subject
from agentic_reporting.core.quality_views import FeedbackKept, WeekCount
from agentic_reporting.core.refusals import LimitReached, NotFound
from agentic_reporting.core.store import ORG, AddOptions, PutOptions, StateStore, store_from_env
from agentic_reporting.core.store.base import MAX_LIMIT
from agentic_reporting.workflows.tower import store as cases
from agentic_reporting.workflows.tower.caller import Caller

RECORD, DAY, WEEK, VISITOR_DAY = "feedback", "feedback_day", "feedback_week", "feedback_visitors"
KEEP_DAYS = 90
VISITOR_THUMBS_A_DAY = 500           # all visitors together: anyone can make a new session
BY_CODE = "code"                     # the counter's name for a signal without an agent


def record(signal: Feedback) -> None:
    """Keep one signal. The same id twice is kept once."""
    store = store_from_env()
    if store is None:
        return
    with _never_raising(signal.signal):
        _keep(store, signal)


def note(signal: Signal, reason: str | None, subject: Subject, by: str, origin: dict[str, Any]) -> None:
    """Keep what code noticed about ``subject`` now. ``origin`` (``ops.origin_of``) says what made it. One
    signal with one reason is kept once per subject."""
    with _never_raising(signal):
        record(Feedback(id=record_id(signal, reason or "", subject.kind, subject.id), at=datetime.now(UTC),
                        signal=signal, reason=reason, subject=subject, by=by, **origin))


def thumb(signal: Signal, subject: Subject, by: str) -> FeedbackKept:
    """Keep a thumb up or down from the page. ``by`` is the caller's ``owner``: a person's, a visitor
    session's, or empty. The session only finds the visitor's own case and own earlier thumb; the
    record says ``visitor``. The agent, prompt and release come from our own record of the subject;
    ``refusals.NotFound`` when there is none. A second thumb on the same subject replaces the first."""
    store = store_from_env()
    origin = _origin(store, subject, by) if store is not None else None
    if store is None or origin is None:
        raise NotFound("no record of what this thumb is about")
    caller = Caller(by)
    thumb_id = record_id("thumb", by, subject.kind, subject.id)
    before = _read(store, thumb_id)
    if before is not None and before.signal == signal:
        return FeedbackKept(id=thumb_id)
    if not caller.signed_in:
        _count_visitor(store)
    if before is not None:
        _take_back(store, before)
    _keep(store, Feedback(id=thumb_id, at=datetime.now(UTC), signal=signal, subject=subject,
                          by=by if caller.signed_in else "visitor", **origin))
    return FeedbackKept(id=thumb_id)


def week_counts() -> list[WeekCount]:
    """How often each signal was given in each week, newest week first."""
    store = store_from_env()
    if store is None:
        return []
    counted: Counter[tuple[str, str]] = Counter()
    for key, body in _all_items(store, WEEK):
        week, _, signal, _ = key.split(".")
        counted[week, signal] += int(body["count"])
    found = [WeekCount(week=week, signal=signal, count=count)  # type: ignore[arg-type]
             for (week, signal), count in counted.items() if count > 0]
    return sorted(found, key=lambda row: (-date.fromisoformat(row.week).toordinal(), row.signal))


def of_day(store: StateStore, day: date) -> list[Feedback]:
    """Every signal of one day (UTC), in the order of its ids."""
    return [Feedback.model_validate(body) for _, body in _all_items(store, DAY, f"{day}.")]


@contextmanager
def _never_raising(signal: str) -> Iterator[None]:
    try:
        yield
    except Exception as error:  # noqa: BLE001  what the signal is about has already happened
        jsonlines.emit({"event": "feedback_lost", "signal": signal, "error": type(error).__name__})


def record_id(*parts: str) -> str:
    """The same id for the same parts, so the same event is kept once however often it is told."""
    return "f-" + hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]


# --- the three items ----------------------------------------------------------------------------------

def _keep(store: StateStore, signal: Feedback) -> None:
    """Write the record, its line for the night, and count it. A second write of the same id only makes
    sure that the first one's line for the night is there."""
    until = int((signal.at + timedelta(days=KEEP_DAYS)).timestamp())
    kept = PutOptions(expires_at=until)
    first = store.put(ORG, RECORD, signal.id, signal.model_dump(mode="json"),
                      PutOptions(create_only=True, expires_at=until))
    told = signal if first else _read(store, signal.id) or signal
    store.put(ORG, DAY, _day_key(told), told.model_dump(mode="json"), kept)
    if first:
        store.add(ORG, WEEK, _week_key(signal), {"count": 1}, AddOptions(expires_at=until))


def _take_back(store: StateStore, signal: Feedback) -> None:
    """Remove a signal that its giver changed."""
    store.delete(ORG, DAY, _day_key(signal))
    if store.delete(ORG, RECORD, signal.id):
        store.add(ORG, WEEK, _week_key(signal), {"count": -1})


def _read(store: StateStore, signal_id: str) -> Feedback | None:
    body = store.get(ORG, RECORD, signal_id)
    return Feedback.model_validate(body) if body is not None else None


def _day_key(signal: Feedback) -> str:
    return f"{signal.at.astimezone(UTC).date()}.{signal.id}"


def _week_key(signal: Feedback) -> str:
    day = signal.at.astimezone(UTC).date()
    monday = day - timedelta(days=day.weekday())
    agent = (signal.agent or BY_CODE).replace(".", "-")         # the four parts are split at the dots
    return f"{monday}.{agent}.{signal.signal}.{signal.reason or 'none'}"


def _all_items(store: StateStore, kind: str, prefix: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every item of ``kind`` whose key starts with ``prefix``, page by page."""
    after = prefix or None
    while items := store.query(ORG, kind, newest_first=False, limit=MAX_LIMIT, after=after):
        for key, body in items:
            if not key.startswith(prefix):
                return
            yield key, body
        after = items[-1][0]


# --- what a thumb is about ----------------------------------------------------------------------------

def _origin(store: StateStore, subject: Subject, owner: str) -> dict[str, Any] | None:
    """Which agent, prompt, model and release made the subject, from our own records."""
    if subject.kind == "answer":
        return ops.origin(store, subject.id)
    if subject.kind == "case":
        return _case_origin(store, subject.id, owner)
    return None


def _case_origin(store: StateStore, case_id: str, owner: str) -> dict[str, Any] | None:
    """A case of the organisation, or the caller's own replay. Its thumb is about the finding, which the
    investigation wrote; a case without a finding was made by the watcher, which is code."""
    for case_owner in filter(None, (ORG, owner)):
        case = cases.read(store, case_owner, case_id)
        if case is not None:
            agent = "investigation" if case.finding is not None else None
            return {"agent": agent, "trace_id": case.trace_id, "release": case.release}
    return None


def _count_visitor(store: StateStore) -> None:
    """Count one thumb of a visitor today; ``LimitReached`` when the day's thumbs are used up."""
    now = datetime.now(UTC)
    options = AddOptions(limits={"count": VISITOR_THUMBS_A_DAY},
                         expires_at=int((now + timedelta(days=2)).timestamp()))
    if store.add(ORG, VISITOR_DAY, str(now.date()), {"count": 1}, options) is None:
        raise LimitReached("Today's thumbs from visitors are used up. They start again at 00:00 UTC.")
