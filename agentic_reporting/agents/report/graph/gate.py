"""The human gate: the run stops, a person decides, and an edited text is checked again."""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from agentic_reporting.agents.report.approval import APPROVER
from agentic_reporting.agents.report.graph.problems import (
    citation_problems_by_section,
    skill_problems_by_section,
    unsupported_by_section,
    warnings_by_section,
)
from agentic_reporting.agents.report.graph.state import ReportState
from agentic_reporting.agents.report.graph.writing import recheck_text
from agentic_reporting.agents.report.render import render
from agentic_reporting.core.clock import iso_now
from agentic_reporting.core.identity import valid_user_id


def read_answer(answer: Any) -> tuple[bool, str, str]:
    """``(approved, decided_by, note)`` from the gate's resume value.

    ``approval.decide`` is the door that checks who may decide; it sends
    ``{"decision", "by", "roles", "note"}``. This is a backstop that fails closed: an answer
    that did not come in that shape (no valid user id, or no approver role) can never
    publish. It is recorded as a rejection. It cannot raise instead: LangGraph keeps the
    first resume value, so a raise here would leave the thread stuck for good.
    """
    if not isinstance(answer, dict):
        return False, "?", ""
    by = answer.get("by") if valid_user_id(answer.get("by")) else "?"
    roles = answer.get("roles") or []
    ok = (answer.get("decision") == "approve" and by != "?"
          and isinstance(roles, list | tuple) and APPROVER in roles)
    return ok, by, str(answer.get("note") or "")


def gate_node(state: ReportState) -> dict[str, Any]:
    """Pause for a human. Resume only through ``approval.decide``. ``decided_at`` is set here,
    once, so a replay of publish or reject writes the same audit row with the same time."""
    if state.get("no_gate"):
        return {"approval": "auto (--no-gate)", "decided_by": "none (--no-gate)",
                "decided_at": iso_now()}
    # Re-run from the top on resume: everything above interrupt() must be pure.
    preview, _, _ = render(state)
    answer = interrupt({
        "thread": state.get("thread"),
        "started_by": state.get("started_by"),
        "report_preview": preview,
        "unsupported": unsupported_by_section(state),
        "citation_problems": citation_problems_by_section(state),
        "skill_problems": skill_problems_by_section(state),
        "attribution_warnings": warnings_by_section(state),
        "draft_failures": state.get("draft_failures", {}),
        "question": "publish?",
    })
    ok, by, note = read_answer(answer)
    out = {"approval": "approved" if ok else "rejected", "decided_by": by,
           "decision_note": note, "decided_at": iso_now()}
    if ok:
        out.update(apply_edits(state, read_edits(answer, state)))
    return out


def read_edits(answer: Any, state: ReportState) -> dict[str, dict[str, str]]:
    """The edits in the gate's answer, kept only if well formed. ``approval.decide`` already
    refused bad ones; this is the backstop for an answer that did not come through it."""
    from agentic_reporting.agents.report.approval import EDIT_CHARS, REASON_CODES
    edits = answer.get("edits") if isinstance(answer, dict) else None
    if not isinstance(edits, dict):
        return {}
    drafts = state.get("drafts") or {}
    return {sid: {"text": e["text"].strip(), "reason": e["reason"]}
            for sid, e in edits.items()
            if sid in drafts and isinstance(e, dict) and isinstance(e.get("text"), str)
            and 0 < len(e["text"].strip()) <= EDIT_CHARS and e.get("reason") in REASON_CODES}


def apply_edits(state: ReportState, edits: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Put each edited text in place of its draft and re-check it. The model's text is kept
    in ``edits`` (with the reason), so the record shows what the person changed."""
    if not edits:
        return {}
    drafts, checks = dict(state.get("drafts") or {}), dict(state.get("checks") or {})
    changed: dict[str, dict[str, Any]] = {}
    for sid, e in edits.items():
        changed[sid] = {"draft_text": drafts[sid]["text"], "reason": e["reason"],
                        "draft_ok": bool((checks.get(sid) or {}).get("ok"))}
        drafts[sid] = {**drafts[sid], "text": e["text"], "numbers_used": []}
        checks[sid] = recheck_text(state, sid, e["text"])
    return {"drafts": drafts, "checks": checks, "edits": changed}
