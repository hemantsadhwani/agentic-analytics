"""What one report run carries from step to step, and how a run is asked for."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

from agentic_reporting.agents.report.approval import SCHEDULER
from agentic_reporting.core.blobs import DEFAULT_ROOT, check_key
from agentic_reporting.core.identity import valid_user_id

DEFAULT_OUT = str(DEFAULT_ROOT)     # the local blob folder when no blob store URL is given
REPAIRS = 1


class ReportState(TypedDict, total=False):
    """Everything one run carries, as plain JSON, so any checkpointer can keep it."""
    thread: str
    spec_path: str
    spec_name: str
    spec_version: str
    spec: dict[str, Any]
    skill: str | None
    skill_checks: dict[str, Any] | None
    db_path: str
    forecast_store: str | None
    out_dir: str                # local blob folder, used when blob_store is None
    blob_store: str | None      # file:///<folder> or s3://<bucket>/<prefix>
    state_store: str | None     # where the audit row goes; None = no audit row
    started_by: str             # a user id, or SCHEDULER for a scheduled run
    provider: str
    model_label: str | None
    no_gate: bool
    generated_at: str
    queries: dict[str, dict[str, Any]]
    forecast_meta: dict[str, dict[str, Any]]
    fetch_failures: dict[str, str]
    cursor: int
    drafts: dict[str, dict[str, Any]]
    draft_failures: dict[str, str]
    checks: dict[str, dict[str, Any]]
    repairs_left: int
    repaired: list[str]
    budget: dict[str, Any]
    stop_reason: str | None
    approval: str | None
    decided_by: str | None
    decided_at: str | None
    decision_note: str
    edits: dict[str, dict[str, Any]]   # section id -> {draft_text, reason}: what a reviewer changed
    report_md: str
    unverified: list[dict[str, str]]
    numbers_checked: int
    published_path: str | None


@dataclass(frozen=True)
class ReportRequest:
    """One report run as asked for: what to report on, where the outputs go, its limits.

    Give ``spec_path`` (a YAML spec) or ``skill`` (a skill name or folder, ADR-0017).
    ``forecast_store`` None means: let the forecast client choose (``FORECAST_STORE``,
    else its default path). ``state_store`` None means: write no audit row (tests, evals).
    ``blob_store`` None means: a local folder at ``out_dir``. ``started_by`` is the user id
    of the person who started the run; the default ``SCHEDULER`` means no person did.
    ``thread`` names the run and its files, so it must be a safe file name; empty gets
    ``<name>-<UTC time>``.
    """

    spec_path: str = ""
    db_path: str | None = None
    out_dir: str = DEFAULT_OUT
    provider: str = "fake"
    no_gate: bool = False
    max_usd: float | None = None
    max_llm_calls: int | None = None
    repairs: int = REPAIRS
    thread: str = ""
    state_store: str | None = None
    forecast_store: str | None = None
    skill: str | None = None
    blob_store: str | None = None
    started_by: str = SCHEDULER


def initial_state(request: ReportRequest) -> ReportState:
    """The graph's first state for one run; raises on a missing spec, a bad user id or thread."""
    spec_path = request.spec_path
    if request.skill:
        from agentic_reporting.agents.report.skills import skill_dir
        spec_path = str(skill_dir(request.skill))
    elif not spec_path:
        raise ValueError("give a spec path or a skill")
    started_by = request.started_by
    if not valid_user_id(started_by):
        raise ValueError(f"started_by must be a user id, got {started_by!r}")
    thread = check_thread(request.thread or f"{Path(spec_path).stem}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}")
    return ReportState(
        thread=thread, spec_path=str(spec_path), spec_name=Path(spec_path).stem,
        skill=Path(spec_path).name if request.skill else None, skill_checks=None,
        db_path=request.db_path or "", forecast_store=request.forecast_store, out_dir=request.out_dir,
        blob_store=request.blob_store, state_store=request.state_store, started_by=started_by,
        provider=request.provider,
        model_label=None, no_gate=request.no_gate, repairs_left=request.repairs, repaired=[], queries={},
        forecast_meta={}, fetch_failures={}, cursor=0, drafts={}, draft_failures={}, checks={},
        budget={"max_usd": request.max_usd, "max_llm_calls": request.max_llm_calls,
                "spent_usd": 0.0, "llm_calls": 0},
        stop_reason=None, approval=None, decided_by=None, decided_at=None, decision_note="",
        unverified=[], numbers_checked=0, published_path=None,
    )


def check_thread(thread: str) -> str:
    """A thread id is one blob-key segment (``[A-Za-z0-9._-]``, 1 to 128): it names files."""
    if "/" in str(thread):
        raise ValueError(f"bad thread id {thread!r}: no '/'")
    try:
        return check_key(thread)
    except ValueError:
        raise ValueError(f"bad thread id {thread!r}: use 1 to 128 of [A-Za-z0-9._-]") from None


