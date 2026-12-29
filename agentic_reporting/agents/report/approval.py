"""Who may decide a report at the gate: one door for the command line and the web API (ADR-0024).

A report run is a shared record (owner ``org``, ADR-0019). Any approver in the organisation
may publish or reject it. So a run is guarded by a *role*, not by *whose* run it is.

``decide`` is the only function that resumes a run paused at the gate. It checks, in this
order, BEFORE it touches the graph:

1. the run is paused at the gate;
2. the user has the ``approver`` role;
3. with the four-eyes rule on, the user who started the run is not the one approving it.

Why before: LangGraph keeps the first answer given to a paused thread. A refused answer that
reached the graph would stick to the thread for good, and no later answer could fix it.
``tests/agents/report/test_report_users.py`` proves a refusal leaves the thread paused and still decidable.

``decided_by`` is ``user.user_id``. It never comes from an environment variable.

**A publish that failed.** The answer is saved before the report is written. If S3 then fails, the
run is no longer paused, but it is not finished either (``unfinished``). ``decide`` then only
finishes it: an approver sends the SAME decision again. The other decision is refused, and the
record keeps the person who decided first.

**Edits (ADR-0027).** An approver may change a section's text before it is published:
``GateAnswer("approve", edits={"headline": {"text": "...", "reason": "too_long"}})``.
Every edit needs a reason code from ``REASON_CODES``. Edits are checked here, before the
graph is touched, like the role: only with ``approve``, only for a section that has a draft,
and the edited text must pass the number checker (a person's number is checked like a
model's). The gate re-checks it too. The edits are what the fine-tuning data is built from
(``reviews.py``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal

from langgraph.types import Command

from agentic_reporting.core.feedback_record import EDIT_REASONS
from agentic_reporting.core.identity import User

APPROVER = "approver"          # the role that may publish or reject a report
SCHEDULER = "scheduler"        # started_by of a scheduled run: no person, the schedule started it
FOUR_EYES_ENV = "REPORT_FOUR_EYES"
NOTE_CHARS = 500               # a decision note longer than this is cut
EDIT_CHARS = 4000              # an edited section longer than this is refused
# Why a reviewer changed a section (ADR-0027, review section D3). One code per edit.
REASON_CODES = EDIT_REASONS


class NotAllowed(PermissionError):
    """This user may not make this decision. Nothing was changed."""


class NotPaused(LookupError):
    """The thread does not exist, or it is not waiting at the gate."""


def four_eyes_on(flag: bool | None = None) -> bool:
    """The four-eyes rule: off by default; ``flag`` wins, else ``$REPORT_FOUR_EYES == "1"``."""
    if flag is not None:
        return flag
    return os.environ.get(FOUR_EYES_ENV, "").strip() == "1"


def check_decision(user: User, decision: str, started_by: str | None,
                   four_eyes: bool | None = None) -> None:
    """Raise ``NotAllowed`` unless ``user`` may make ``decision``. Pure: reads no store."""
    if decision not in ("approve", "reject"):
        raise ValueError(f"decision must be 'approve' or 'reject', got {decision!r}")
    if not user.has_role(APPROVER):
        raise NotAllowed(f"user {user.user_id!r} does not have the {APPROVER!r} role")
    if decision == "approve" and four_eyes_on(four_eyes) and user.user_id == started_by:
        # the caller IS the starter: "you", never their id (a Cognito sub means nothing to a person)
        raise NotAllowed("four-eyes rule: you started this run, so another approver must "
                         "approve it (rejecting it is allowed)")


def check_edits(edits: dict[str, Any] | None, decision: str,
                state: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Clean ``edits`` or raise ``ValueError``. Pure: reads only the paused run's state.

    Returns ``{section id: {"text", "reason"}}``. An edit whose text equals the draft is
    dropped (nothing changed, so it is an unchanged approval)."""
    if not edits:
        return {}
    if decision != "approve":
        raise ValueError("edits go with an approval; a rejected report publishes nothing")
    if not isinstance(edits, dict):
        raise ValueError("edits must be {section id: {text, reason}}")
    from agentic_reporting.agents.report.graph import recheck_text
    drafts = state.get("drafts") or {}
    out: dict[str, dict[str, str]] = {}
    for sid, e in edits.items():
        if sid not in drafts:
            raise ValueError(f"no drafted section {sid!r} to edit")
        text = (e or {}).get("text") if isinstance(e, dict) else None
        reason = (e or {}).get("reason") if isinstance(e, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > EDIT_CHARS:
            raise ValueError(f"edit of {sid!r}: give the new text, 1 to {EDIT_CHARS} characters")
        if reason not in REASON_CODES:
            raise ValueError(f"edit of {sid!r}: reason must be one of {', '.join(REASON_CODES)}")
        text = text.strip()
        if text == drafts[sid].get("text", "").strip():
            continue
        bad = recheck_text(state, sid, text)["unsupported"]
        if bad:
            raise ValueError(f"edit of {sid!r}: these numbers are not in the section's facts: "
                             f"{', '.join(bad)}. Use the facts' numbers, or no number")
        out[sid] = {"text": text, "reason": reason}
    return out


def is_paused(snap: Any) -> bool:
    """True if a graph snapshot is waiting at the gate for a human."""
    return tuple(snap.next) == ("gate",) and any(t.interrupts for t in snap.tasks)


def unfinished(snap: Any) -> str | None:
    """"approved" or "rejected" when the gate was answered but the run stopped before its end."""
    decision = snap.values.get("approval")
    return decision if snap.next and decision in ("approved", "rejected") else None


@dataclass(frozen=True)
class GateAnswer:
    """A reviewer's answer at the gate: the decision, an optional note and optional section edits."""

    decision: Literal["approve", "reject"]
    note: str = ""
    edits: dict[str, Any] | None = None


def decide(graph: Any, thread: str, user: User, answer: GateAnswer, *,
           four_eyes: bool | None = None) -> dict[str, Any]:
    """Check, then resume ``thread`` with this user's answer. Returns the final state.

    Raises ``NotPaused``, ``NotAllowed`` or ``ValueError`` (a bad edit) without resuming
    anything.
    """
    from agentic_reporting.agents.report.graph import config
    cfg = config(thread)
    snap = graph.get_state(cfg)
    if not snap.values:
        raise NotPaused(f"no thread {thread!r}")
    recorded = unfinished(snap)
    if recorded:
        check_decision(user, answer.decision, snap.values.get("started_by"), four_eyes)
        return _finish(graph, cfg, recorded, answer.decision)
    if not is_paused(snap):
        raise NotPaused(f"thread {thread!r} is not paused at the gate")
    check_decision(user, answer.decision, snap.values.get("started_by"), four_eyes)
    clean = check_edits(answer.edits, answer.decision, snap.values)
    resume = {"decision": answer.decision, "by": user.user_id, "roles": sorted(user.roles),
              "note": (answer.note or "").strip()[:NOTE_CHARS]}
    if clean:
        resume["edits"] = clean
    # durability="sync": each step is saved before the next starts, as in the CLI.
    for _ in graph.stream(Command(resume=resume), cfg, stream_mode="updates", durability="sync"):
        pass
    return graph.get_state(cfg).values


def _finish(graph: Any, cfg: dict[str, Any], recorded: str, decision: str) -> dict[str, Any]:
    """Run the steps after the gate that failed before. Returns the final state."""
    if {"approve": "approved", "reject": "rejected"}[decision] != recorded:
        raise NotPaused(f"this report was already {recorded}, but the last step did not finish. "
                        "Send the same decision again to finish it")
    for _ in graph.stream(None, cfg, stream_mode="updates", durability="sync"):
        pass
    return graph.get_state(cfg).values
