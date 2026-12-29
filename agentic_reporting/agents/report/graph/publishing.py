"""The steps after the gate: render, publish or reject, and the audit row either way."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.graph.state import DEFAULT_OUT, ReportState, check_thread
from agentic_reporting.agents.report.render import render
from agentic_reporting.core import audit
from agentic_reporting.core.blobs import BlobStore, LocalBlobs, open_blobs
from agentic_reporting.core.clock import iso_now
from agentic_reporting.core.store import StateStore, open_store


def render_node(state: ReportState) -> dict[str, Any]:
    """The Markdown report, with any number still unsupported replaced by a mark."""
    md, unverified, checked = render(state)
    return {"report_md": md, "unverified": unverified, "numbers_checked": checked}


def report_key(state: ReportState) -> str:
    """``reports/<skill or spec>/<thread>``: add ``.md`` or ``.html``. One file pair per run."""
    name = state.get("skill") or state["spec_name"]
    return f"reports/{name}/{state['thread']}"


def preview_key(thread: str) -> str:
    """Where the approver's preview is kept."""
    return f"previews/{check_thread(thread)}.html"


def blobs_for(state: ReportState) -> BlobStore:
    """The run's blob store: its URL if it has one, else the local folder ``out_dir``."""
    if state.get("blob_store"):
        return open_blobs(state["blob_store"])
    return LocalBlobs(state.get("out_dir") or DEFAULT_OUT)


def store_for(state: ReportState) -> StateStore | None:
    """The run's state store, or None (no audit row). ``memory://`` opens a new, empty store
    on every call, so tests that use one inject it into ``build_graph`` instead."""
    return open_store(state["state_store"]) if state.get("state_store") else None


def write_preview(state: ReportState, blobs: BlobStore | None = None) -> str:
    """Write the page the approver reads at the gate; return its location.

    Under ``previews/``, never under ``reports/``: nothing is published before a decision.
    """
    from agentic_reporting.agents.report.render_html import render_html
    blobs = blobs or blobs_for(state)
    return blobs.put(preview_key(state["thread"]), render_html(state).encode("utf-8"),
                     "text/html; charset=utf-8")


def audit_row(state: ReportState, decision: str, published: str | None) -> dict[str, Any]:
    """What the audit trail keeps about one decision."""
    label = state.get("model_label") or f"{state.get('provider') or '?'}/?"
    prov, _, model = label.partition("/")
    budget = state.get("budget", {})
    if published is None:     # rejected: count what the reviewer saw
        _, unverified, checked = render(state)
    else:
        unverified, checked = state.get("unverified", []), state.get("numbers_checked", 0)
    return {
        "thread": state.get("thread") or "?", "spec": state["spec_name"],
        "spec_version": state.get("spec_version") or "?", "provider": prov,
        "model": model or "?", "usd": float(budget.get("spent_usd") or 0.0),
        "llm_calls": int(budget.get("llm_calls") or 0),
        "sections": len(state["spec"]["sections"]), "numbers_checked": checked,
        "unverified": len(unverified), "decision": decision,
        "started_by": state.get("started_by") or "?",
        "decided_by": state.get("decided_by") or "?", "note": state.get("decision_note") or "",
        "published_path": published, "created_at": state.get("decided_at") or iso_now(),
    }


def publish_node(state: ReportState, store: StateStore | None = None,
                 blobs: BlobStore | None = None) -> dict[str, Any]:
    """Write the report pair through the blob store, then the audit row. A replay after a
    crash writes the same keys again (same bytes) and no second audit row."""
    from agentic_reporting.agents.report.render_html import render_html
    blobs = blobs or blobs_for(state)
    key = report_key(state)
    where = blobs.put(f"{key}.md", state["report_md"].encode("utf-8"), "text/markdown; charset=utf-8")
    blobs.put(f"{key}.html", render_html(state).encode("utf-8"), "text/html; charset=utf-8")
    store = store or store_for(state)
    if store is not None:
        audit.record(store, audit_row(state, state.get("approval") or "?", where))
        _record_review(store, state, where)
    return {"published_path": where, "stop_reason": state.get("stop_reason") or "published"}


def reject_node(state: ReportState, store: StateStore | None = None) -> dict[str, Any]:
    """Record the rejection; no file is written."""
    store = store or store_for(state)
    if store is not None:
        audit.record(store, audit_row(state, "rejected", None))
        _record_review(store, state, None)
    return {"stop_reason": state.get("stop_reason") or "rejected"}


def _record_review(store: StateStore, state: ReportState, published: str | None) -> None:
    """One ``gate_review`` record per decision a person made (ADR-0027). A ``--no-gate`` run
    had no reviewer, so it is not a review."""
    if state.get("no_gate"):
        return
    from agentic_reporting.agents.report import reviews
    reviews.record(store, reviews.review_record(state, published))
