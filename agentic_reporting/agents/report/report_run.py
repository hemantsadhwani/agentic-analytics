"""One report run, from "queued" to the human gate: the work of the report Lambda.

``Web.run`` (``web_api``) writes the run's row and starts this function by its thread id only. So
the worker never trusts a caller for "who": the row says which skill and who started it. If the
thread already has a checkpoint (AWS retried after a timeout), the run goes on from its last saved
step. What the run spent on models goes on everybody's daily budget (``day_budget``), also when the
run failed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentic_reporting.agents.report import report_rows
from agentic_reporting.api.demo_api import log
from agentic_reporting.core import metrics
from agentic_reporting.core.identity import ORG

if TYPE_CHECKING:
    from agentic_reporting.api.web_api import Web

OPEN = ("queued", "running")      # a run the report Lambda may still work on


def run_report(thread: str, web: Web, *, db: str | Path, provider: Any = None,
               forecast_store: str | None = None) -> dict[str, Any]:
    """Run one queued report to the gate. Called by the report Lambda (or a test)."""
    from agentic_reporting.agents.report.graph import build_graph, config
    row = web.store.get(ORG, report_rows.KIND, thread) if report_rows.valid_thread(thread) else None
    if row is None or row.get("status") not in OPEN:
        log({"event": "report_skipped", "thread": thread, "status": (row or {}).get("status")})
        return row or {"thread": thread, "status": "unknown"}
    why = _refusal(web, provider)
    if why:
        row.update(status="failed", error=why)
        report_rows.save(web.store, row, web.clock())
        return row
    row["status"] = "running"
    report_rows.save(web.store, row, web.clock())
    graph = build_graph(web.checkpointer, provider=provider, store=web.store, blobs=web.blobs)
    request = _request(web, row, db, provider, forecast_store)
    try:
        _to_the_gate(web, row, graph, request)
    except Exception as e:  # noqa: BLE001  record the failure on the row the page reads
        row.update(status="failed", error=f"{type(e).__name__}: {str(e)[:200]}")
    return _ended(web, row, _spent(graph, config(thread)))


def _refusal(web: Web, provider: Any) -> str | None:
    """Why no run may start now, or None. The cloud never drafts with the fake model."""
    if not web.enabled:
        return "paused by its owner (kill switch)"
    if provider is None and os.environ.get("LLM_PROVIDER", "").strip().lower() in ("", "fake"):
        return "no real model is configured (LLM_PROVIDER)"
    return None


def _request(web: Web, row: dict[str, Any], db: str | Path, provider: Any,
             forecast_store: str | None) -> Any:
    """What the graph starts from: the row's skill and starter, and the caps on one run."""
    from agentic_reporting.agents.report.graph import ReportRequest
    name = os.environ.get("LLM_PROVIDER", "").strip().lower()
    return ReportRequest(
        skill=str(web.skills_root / row["skill"]), db_path=str(db),
        provider=getattr(provider, "name", None) or name, thread=row["thread"],
        started_by=row["started_by"], blob_store=web.blob_url, state_store=web.store_url,
        forecast_store=forecast_store,
        max_llm_calls=int(os.environ.get("REPORT_MAX_LLM_CALLS", "20")),
        max_usd=float(os.environ.get("REPORT_MAX_USD", "0.05")))


def _to_the_gate(web: Web, row: dict[str, Any], graph: Any, request: Any) -> None:
    """Run the graph until it pauses, and write the preview and the row's new status."""
    from agentic_reporting.agents.report.approval import is_paused
    from agentic_reporting.agents.report.graph import config, initial_state, preview_key, write_preview
    cfg = config(row["thread"])
    snap = graph.get_state(cfg)
    if not is_paused(snap):            # a retry may find the run already at the gate
        payload = None if snap.values else initial_state(request)
        for _ in graph.stream(payload, cfg, stream_mode="updates", durability="sync"):
            pass
        snap = graph.get_state(cfg)
    if is_paused(snap):
        write_preview(snap.values, web.blobs)
        row.update(status="paused", preview=preview_key(row["thread"]),
                   summary=report_rows.summary(snap.values))
    else:
        row.update(status="stopped", error=snap.values.get("stop_reason") or "did not reach the gate")


def _spent(graph: Any, cfg: dict[str, Any]) -> float:
    """The run's model dollars, from its last saved step; 0 when that cannot be read."""
    try:
        budget = graph.get_state(cfg).values.get("budget") or {}
        return float(budget.get("spent_usd") or 0.0)
    except Exception as e:  # noqa: BLE001  the run's own result matters more than its count
        log({"event": "budget_spend_failed", "error": type(e).__name__})
        return 0.0


def _ended(web: Web, row: dict[str, Any], usd: float) -> dict[str, Any]:
    """Save how the run ended, count its dollars, log it, and count a run that did not reach the
    gate. The worker itself ends normally, so only this count tells the alarm (``observability.tf``)."""
    report_rows.save(web.store, row, web.clock())
    if web.budget is not None:
        web.budget.spend(usd)
    log({"event": "report_run", "thread": row["thread"], "status": row["status"],
         "summary": row.get("summary"), "error": row.get("error")})
    if row["status"] != "paused":
        metrics.count("ReportFailures")
    return row
