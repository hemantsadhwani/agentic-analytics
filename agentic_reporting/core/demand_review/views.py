"""A remote task, as the page sees it: ``ReviewView`` (the page's contract), built by code.

    base, who = view_from_task(task, link, agent=agent, now=now)   # viewer-neutral, plus the user ids
    view = for_viewer(base, who, viewer)              # the viewer's own flags filled in

**Only typed data parts are read.** The verdict is the one data part of the artifact named
``forecast-review``, validated as ``ReviewVerdict``; a refusal is a data part of kind
``forecast_review_refusal`` (in the status message or an artifact), validated as ``Refusal``.
A part that fails validation, or is larger than ``MAX_PART_BYTES``, is not guessed at: the view
says ``not_understood`` and shows nothing from it. Text parts are read for one thing only: the
agent's status line, cut to 200 characters. The page shows it labelled as the agent's words.

**User ids never reach the browser.** The verdict names who asked (``requested_by``) and who
signed (``sign_off.by``). Code keeps both beside the view (``Who``) and turns them into
booleans for the person looking: ``requested_by_you`` and ``sign_off.by_you``.

**Nothing here feeds a model.** The note and the status text are display strings; no prompt is
built from them anywhere in the sales assistant (``tests/demand_agent/test_demand_review_routes.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agentic_reporting.core.demand_review.contract import (
    PERIOD,
    Basis,
    Decision,
    Miss,
    ModelRow,
    Record,
    Refusal,
    ReviewVerdict,
    Verdict,
    from_wire,
)

MAX_PART_BYTES = 32_000           # a verdict is about 3 KB; far bigger is not one we understand
MAX_STATUS = 200
VERDICT_ARTIFACT = "forecast-review"
PROTOCOL = "A2A 1.0"
STATES: dict[str, str] = {
    "TASK_STATE_SUBMITTED": "submitted",
    "TASK_STATE_WORKING": "working",
    "TASK_STATE_INPUT_REQUIRED": "input_required",
    "TASK_STATE_COMPLETED": "completed",
    "TASK_STATE_REJECTED": "rejected",
    "TASK_STATE_FAILED": "failed",
    "TASK_STATE_CANCELED": "canceled",
}
FINISHED = frozenset({"completed", "rejected", "failed", "canceled"})
State = Literal["submitted", "working", "input_required", "completed", "rejected", "failed",
                "canceled", "unknown"]
SignBlock = Literal["", "sign_in", "not_a_planner", "four_eyes"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


class ShownSignOff(_View):
    """The verdict's sign-off without the signer's id."""
    decision: Decision
    comment: str = ""
    at: str


class VerdictView(_View):
    """The agent's ``ReviewVerdict`` as the page gets it: every field as the agent sent it,
    except ``requested_by`` (dropped) and ``sign_off.by`` (dropped)."""
    kind: Literal["forecast_review"] = "forecast_review"
    version: Literal[1] = 1
    review_id: str
    series_id: str
    period: str = Field(pattern=PERIOD)
    record: Record
    champion: str
    best_other: str
    gain_pct: float
    models: list[ModelRow]
    miss: Miss
    verdict: Verdict
    reasons: list[str]
    note: str
    note_source: Literal["model", "code"]
    basis: Basis
    model_calls: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    sign_off: ShownSignOff | None = None


class RefusalView(_View):
    code: str
    message: str


class SignOffView(_View):
    decision: Decision
    comment: str = ""
    at: str
    by_you: bool = False


class AgentInfo(_View):
    """Which agent, where its card is, how it was reached."""
    name: str
    card_url: str
    protocol: Literal["A2A 1.0"] = PROTOCOL
    binding: Literal["HTTP+JSON"] = "HTTP+JSON"
    task_id: str


class ReviewView(_View):
    """One forecast review on the demand-planning agent, for one person looking at it.

    ``state`` is the A2A task state in short form (``unknown`` for any other). ``can_sign`` is
    true only while the review waits for a decision and the viewer is signed in, in the group
    ``demand-planner`` and not the person who asked; ``sign_block`` says why not. The demand
    agent enforces both rules itself: these two fields only let the page explain itself before
    the click. ``not_understood``: the agent sent a part that failed its contract; nothing from
    it is shown."""
    id: str
    state: State
    status_text: str = Field(default="", max_length=MAX_STATUS)
    series_id: str
    period: str
    verdict: VerdictView | None = None
    refusal: RefusalView | None = None
    sign_off: SignOffView | None = None
    requested_by_you: bool = False
    can_sign: bool = False
    sign_block: SignBlock = ""
    not_understood: bool = False
    agent: AgentInfo
    trace_id: str
    updated_at: str


class ReviewEnvelope(_View):
    """``available``: false when the feature is off here or the agent's card failed its check;
    then ``review`` is null and nothing was called."""
    available: bool
    review: ReviewView | None = None


class ReviewList(_View):
    available: bool
    reviews: list[ReviewView] = Field(default_factory=list)


@dataclass(frozen=True)
class Who:
    """The user ids behind a view. Kept on the server; never in a ``ReviewView``."""
    requested_by: str | None = None
    signed_by: str | None = None


@dataclass(frozen=True)
class Viewer:
    """The person looking: ``user_id`` None when not signed in."""
    user_id: str | None = None
    planner: bool = False


@dataclass(frozen=True)
class Link:
    """Our own side of one review, as the sales assistant sent it and recorded it: the task id,
    the series and month asked about, the trace id, and the investigation that found the miss.
    The agent's word is never taken for these."""
    task_id: str
    series_id: str
    period: str
    trace_id: str
    investigation_id: str | None = None


# --- reading a task ---------------------------------------------------------------------------

def _size(v: Any) -> int:
    import json
    return len(json.dumps(v, ensure_ascii=False, default=str).encode("utf-8"))


def _parts(container: Any) -> list[dict[str, Any]]:
    parts = container.get("parts") if isinstance(container, dict) else None
    return [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []


def status_text(task: dict[str, Any]) -> str:
    """The text parts of the status message, joined, whitespace collapsed, at most 200 chars."""
    words = " ".join(p["text"] for p in _parts(task["status"].get("message"))
                     if isinstance(p.get("text"), str))
    words = re.sub(r"\s+", " ", words).strip()
    return words if len(words) <= MAX_STATUS else words[:MAX_STATUS - 1].rstrip() + "…"


def _data_parts(task: dict[str, Any]) -> list[dict[str, Any]]:
    """Every data part in the status message and in the artifacts, in that order."""
    out = [p["data"] for p in _parts(task["status"].get("message")) if "data" in p]
    for a in task.get("artifacts") or []:
        out += [p["data"] for p in _parts(a) if "data" in p]
    return out


def read_refusal(task: dict[str, Any]) -> tuple[Refusal | None, bool]:
    """(the refusal, whether a refusal-like part failed its contract)."""
    for d in _data_parts(task):
        if isinstance(d, dict) and d.get("kind") == "forecast_review_refusal":
            if _size(d) > MAX_PART_BYTES:
                return None, True
            try:
                return Refusal.model_validate(from_wire(d)), False
            except (ValidationError, ValueError):
                return None, True
    return None, False


def read_verdict(task: dict[str, Any]) -> tuple[ReviewVerdict | None, bool]:
    """(the verdict, whether the verdict artifact failed its contract). The artifact named
    ``forecast-review`` must hold exactly one data part, a valid ``ReviewVerdict``."""
    arts = [a for a in task.get("artifacts") or []
            if isinstance(a, dict) and a.get("name") == VERDICT_ARTIFACT]
    if not arts:
        return None, False
    data = [p["data"] for a in arts for p in _parts(a) if "data" in p]
    if len(data) != 1 or _size(data[0]) > MAX_PART_BYTES:
        return None, True
    try:
        return ReviewVerdict.model_validate(from_wire(data[0])), False
    except (ValidationError, ValueError):
        return None, True


def _when(task: dict[str, Any], now: float) -> str:
    raw = task["status"].get("timestamp")
    if isinstance(raw, str):
        try:
            t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if t.tzinfo is not None:
                return t.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        except ValueError:
            pass
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def view_from_task(task: dict[str, Any], link: Link, *, agent: AgentInfo,
                   now: float) -> tuple[ReviewView, Who]:
    """The viewer-neutral view of a task (every viewer flag false) and the user ids behind it.
    The series, month and trace id come from ``link``, the sales assistant's own record, which
    sent them; the agent's metadata is not trusted for them."""
    state = STATES.get(task["status"]["state"], "unknown")
    verdict, bad_verdict = read_verdict(task)
    refusal, bad_refusal = read_refusal(task) if state in ("rejected", "failed") else (None, False)
    if verdict is not None and (verdict.series_id != link.series_id or verdict.period != link.period):
        verdict, bad_verdict = None, True           # a verdict about something we did not ask
    meta = task.get("metadata") if isinstance(task.get("metadata"), dict) else {}
    requested = verdict.requested_by if verdict else meta.get("requestedBy")
    who = Who(requested_by=requested if isinstance(requested, str) else None,
              signed_by=verdict.sign_off.by if verdict and verdict.sign_off else None)
    shown = None
    sign_off = None
    if verdict is not None:
        d = verdict.model_dump(exclude={"requested_by"})
        if verdict.sign_off is not None:
            d["sign_off"] = {k: v for k, v in d["sign_off"].items() if k != "by"}
            sign_off = SignOffView(decision=verdict.sign_off.decision, comment=verdict.sign_off.comment,
                                   at=verdict.sign_off.at)
        shown = VerdictView.model_validate(d)
    view = ReviewView(
        id=task["id"], state=state, status_text=status_text(task), series_id=link.series_id,
        period=link.period, verdict=shown,
        refusal=RefusalView(code=refusal.code, message=refusal.message) if refusal else None,
        sign_off=sign_off, not_understood=bad_verdict or bad_refusal,
        agent=agent.model_copy(update={"task_id": task["id"]}), trace_id=link.trace_id,
        updated_at=_when(task, now))
    return view, who


def for_viewer(base: ReviewView, who: Who, viewer: Viewer) -> ReviewView:
    """The same view with the viewer's own flags. A visitor who is not signed in gets false
    everywhere and ``sign_block`` "sign_in" while the review waits."""
    mine = viewer.user_id is not None and viewer.user_id == who.requested_by
    upd: dict[str, Any] = {"requested_by_you": mine, "can_sign": False, "sign_block": ""}
    if base.state == "input_required":
        if viewer.user_id is None:
            upd["sign_block"] = "sign_in"
        elif not viewer.planner:
            upd["sign_block"] = "not_a_planner"
        elif mine:
            upd["sign_block"] = "four_eyes"
        elif base.verdict is not None:            # nothing to sign that we could show
            upd["can_sign"] = True
    if base.sign_off is not None:
        by_you = viewer.user_id is not None and viewer.user_id == who.signed_by
        upd["sign_off"] = base.sign_off.model_copy(update={"by_you": by_you})
    return base.model_copy(update=upd)
