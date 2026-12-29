"""The steps before the gate: load, query, fetch, draft, check and repair."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.draft import Repair, draft_section
from agentic_reporting.agents.report.graph.problems import section_problems
from agentic_reporting.agents.report.graph.state import ReportState
from agentic_reporting.agents.report.skill_checks import SkillChecks, skill_problems
from agentic_reporting.core.check import RowText, check_section, row_labels
from agentic_reporting.core.clock import iso_now
from agentic_reporting.data.forecast_source import fetch_section
from agentic_reporting.data.query import run_query
from agentic_reporting.data.spec import load_spec, spec_version


def make_provider(name: str | None) -> Any:
    """The model provider by name; the offline fake one by default."""
    from agentic_reporting.core.providers import get_provider
    return get_provider(name or "fake")


def load_node(state: ReportState) -> dict[str, Any]:
    """Load the spec or the skill. Both give a ``ReportSpec`` and a version; a skill also
    gives its extra checks. One code path from here on."""
    checks = None
    if state.get("skill"):
        from agentic_reporting.agents.report.skills import load_skill
        sk = load_skill(state["spec_path"])
        spec, version, checks = sk.spec, sk.version, sk.checks.model_dump()
    else:
        spec, version = load_spec(state["spec_path"]), spec_version(state["spec_path"])
    db = state.get("db_path") or spec.db
    if not db:
        raise ValueError("no data source: pass --db or set `db:` in the spec")
    return {"spec": spec.model_dump(), "db_path": db, "spec_version": version,
            "skill_checks": checks,
            "generated_at": iso_now()}


def query_all_node(state: ReportState) -> dict[str, Any]:
    """Run the SQL of every section that has SQL (forecast sections are fetched next)."""
    return {"queries": {s["id"]: run_query(state["db_path"], s["sql"]).to_dict()
                        for s in state["spec"]["sections"] if s.get("sql")}}


def fetch_node(state: ReportState) -> dict[str, Any]:
    """Fill ``queries`` for every section whose rows come from a forecast tool.

    The tool's ``meta`` is kept per section, for the provenance line under it. A section the
    server refused or could not answer goes into ``fetch_failures`` and is not drafted.
    """
    queries = dict(state.get("queries", {}))
    meta: dict[str, dict[str, Any]] = {}
    failures: dict[str, str] = {}
    for s in state["spec"]["sections"]:
        if not s.get("source"):
            continue
        queries[s["id"]], m, why = fetch_section(s["source"], state.get("forecast_store"))
        if m:
            meta[s["id"]] = m
        if why:
            failures[s["id"]] = why
    return {"queries": queries, "forecast_meta": meta, "fetch_failures": failures}


def _draft_many(state: ReportState, provider: Any, ids: list[str],
                unsupported: dict[str, list[str]] | None = None) -> dict[str, Any]:
    provider = provider or make_provider(state.get("provider"))
    budget = dict(state["budget"])
    drafts = dict(state.get("drafts", {}))
    failures = dict(state.get("draft_failures", {}))
    stop = state.get("stop_reason")
    label = state.get("model_label")
    by_id = {s["id"]: s for s in state["spec"]["sections"]}
    unavailable = state.get("fetch_failures") or {}
    for sid in ids:
        if sid in unavailable:          # no rows to write from: say why, make no model call
            failures[sid] = f"forecast unavailable ({unavailable[sid]})"
            continue
        prev = drafts.get(sid, {}).get("text")
        repair = Repair((unsupported or {}).get(sid), prev)
        d, why = draft_section(provider, by_id[sid], state["queries"][sid], budget, repair)
        if d is not None:
            drafts[sid] = d
            failures.pop(sid, None)
            label = label or d.get("provider")
        else:
            failures[sid] = why or "failed"
            if why and why.startswith("budget"):
                stop = "budget"
    return {"drafts": drafts, "draft_failures": failures, "budget": budget,
            "stop_reason": stop, "model_label": label}


def draft_node(state: ReportState, provider: Any = None) -> dict[str, Any]:
    """Draft the section at ``cursor`` and advance it (the edge loops back until done)."""
    i = state.get("cursor", 0)
    sid = state["spec"]["sections"][i]["id"]
    out = _draft_many(state, provider, [sid])
    out["cursor"] = i + 1
    return out


def check_text(state: ReportState, sid: str, text: str,
               numbers_used: list[dict[str, Any]] | None) -> dict[str, Any]:
    """The number checker on one section's text, then the skill's own rules (if any).
    ``numbers_used=None`` skips citations: a person's edit cites nothing."""
    q = state["queries"][sid]
    c = check_section(text, q["facts"], q["dates_ok"], numbers_used,
                      RowText(row_labels(q.get("columns", []), q.get("rows", [])))).to_dict()
    if state.get("skill_checks"):
        rules = SkillChecks.model_validate(state["skill_checks"])
        c["skill_problems"] = skill_problems(rules, sid, text, c["matched"])
        c["ok"] = c["ok"] and not c["skill_problems"]
    return c


def recheck_text(state: ReportState, sid: str, text: str) -> dict[str, Any]:
    """Check a reviewer's edited text: the same checker, no citations."""
    return check_text(state, sid, text, None)


def check_node(state: ReportState) -> dict[str, Any]:
    """The number checker on every drafted section, exactly as for a plain spec; then, for a
    skill, its extra rules. They can only add problems: a section the number checker failed
    stays failed whatever the skill says."""
    checks = {}
    for s in state["spec"]["sections"]:
        sid = s["id"]
        d = state.get("drafts", {}).get(sid)
        if d is None:
            continue
        checks[sid] = check_text(state, sid, d["text"], d.get("numbers_used") or [])
    return {"checks": checks}


def repair_node(state: ReportState, provider: Any = None) -> dict[str, Any]:
    """Draft the failing sections again, once, told what was wrong."""
    failing = {sid: section_problems(c) for sid, c in state["checks"].items() if not c["ok"]}
    out = _draft_many(state, provider, list(failing), failing)
    out["repairs_left"] = state.get("repairs_left", 0) - 1
    out["repaired"] = [*state.get("repaired", []), *failing]
    return out
