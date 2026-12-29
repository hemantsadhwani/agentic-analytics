"""The rows of report runs started on the web: written once, listed newest first, decided once.

A row (owner ``org``, kind ``report_run``, key = the thread) says what the page shows: who
started the run, its status, where its page is.

* **Newest first.** A store lists by key, and the key starts with the report's name. So each run
  also gets a small time item (kind ``report_time``, key ``<started_at>|<thread>``), written
  before the row, as the audit log does (``audit.py``). ``newest`` reads the time items, then
  adds rows written before they existed.
* **A run nobody works on.** The worker marks its own failure. If AWS stops it, no code runs. So a
  row that has said "queued" or "running" longer than a worker can live is SHOWN as failed
  (``shown``). Nothing is written: if AWS still delivers the call, the run goes on and says so.
* **One decision at a time.** ``claim`` is one conditional write. Two approvers who answer at the
  same moment cannot both reach the gate. A claim ends with the request, or after
  ``CLAIM_SECONDS`` if the request died.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.agents.report.checkpoint import KEEP_DAYS
from agentic_reporting.core.store.base import MAX_LIMIT, ORG, AddOptions, PutOptions, StateStore

KIND = "report_run"
TIME_KIND = "report_time"
CLAIM_KIND = "report_claim"
COUNT_KIND = "report_runs"                  # daily counters: one per person, one for the team
LISTED = 50                                 # runs on the page
CLAIM_SECONDS = 60                          # longer than a request may take (30 s)
# Seconds without a write after which nobody is working on the run. Running: a Lambda lives 900 s
# at most, and AWS starts its one retry a minute or two later. Queued: AWS drops a call that
# waited an hour (web.tf, maximum_event_age_in_seconds). Paused: its checkpoint is deleted then.
STALE_SECONDS = {"running": 20 * 60, "queued": 65 * 60, "paused": KEEP_DAYS * 86400}
_THREAD = re.compile(r"[A-Za-z0-9._-]{1,128}")     # a thread id: one safe file-name segment
UNDECIDED = f"Nobody decided within {KEEP_DAYS} days, so the draft was deleted. Start it again."
STALLED = "The run stopped before it finished. Nothing was published; start it again."


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")


def valid_thread(thread: str) -> bool:
    return _THREAD.fullmatch(thread) is not None


def create(store: StateStore, row: dict[str, Any]) -> None:
    """Write a new run: its time item first, so a run that exists is always listed."""
    store.put(ORG, TIME_KIND, f"{row['started_at']}|{row['thread']}", {"thread": row["thread"]},
              PutOptions(create_only=True))
    store.put(ORG, KIND, row["thread"], row, PutOptions(create_only=True))


def save(store: StateStore, row: dict[str, Any], now: float) -> None:
    """Write the run's row again, with the time of this write."""
    row["updated_at"] = iso(now)
    store.put(ORG, KIND, row["thread"], row)


def newest(store: StateStore) -> list[dict[str, Any]]:
    """The newest runs first, at most ``LISTED``."""
    rows = {row["thread"]: row for _, row in store.query(ORG, KIND, limit=MAX_LIMIT)}
    for _, item in store.query(ORG, TIME_KIND, newest_first=True, limit=LISTED):
        thread = item["thread"]
        if thread not in rows and (row := store.get(ORG, KIND, thread)) is not None:
            rows[thread] = row
    return sorted(rows.values(), key=lambda row: row.get("started_at", ""), reverse=True)[:LISTED]


def shown(store: StateStore, row: dict[str, Any], now: float) -> dict[str, Any]:
    """The row as the page should show it. Never written back."""
    status = row.get("status")
    if status == "paused":                  # it may have been decided on the command line
        from agentic_reporting.core import audit
        done = audit.find(store, row["thread"])
        if done:
            return {**row, "status": done["decision"], "decided_by": done["decided_by"]}
    limit = STALE_SECONDS.get(status or "")
    last_write = row.get("updated_at") or row.get("started_at") or ""
    if limit is not None and last_write < iso(now - limit):
        return {**row, "status": "failed", "error": UNDECIDED if status == "paused" else STALLED}
    return row


def claim(store: StateStore, thread: str, user_id: str, now: float) -> bool:
    """True if this request may answer the gate now; False while another one is answering it."""
    return store.put(ORG, CLAIM_KIND, thread, {"by": user_id},
                     PutOptions(create_only=True, expires_at=int(now) + CLAIM_SECONDS))


def release(store: StateStore, thread: str) -> None:
    store.delete(ORG, CLAIM_KIND, thread)


def count_run(store: StateStore, owner: str, cap: int, now: float) -> bool:
    """Count one run for ``owner`` today; False if today's cap is already reached."""
    midnight = (math.floor(now / 86400) + 1) * 86400
    options = AddOptions(limits={"runs": cap}, expires_at=int(midnight + 2 * 86400))
    return store.add(owner, COUNT_KIND, iso(now)[:10], {"runs": 1}, options) is not None


def summary(state: dict[str, Any]) -> dict[str, Any]:
    """What the approver sees next to the preview: the checker's counts and the cost."""
    from agentic_reporting.agents.report.graph import unsupported_by_section
    from agentic_reporting.agents.report.render import render
    _, unverified, checked = render(state)
    budget = state.get("budget") or {}
    return {"sections": len(state.get("spec", {}).get("sections", [])),
            "numbers_checked": checked, "unverified": len(unverified),
            "unsupported": unsupported_by_section(state),
            "not_drafted": state.get("draft_failures") or {},
            "llm_calls": budget.get("llm_calls"), "usd": budget.get("spent_usd"),
            "model": state.get("model_label")}
