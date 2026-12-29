"""Report generation as a LangGraph ``StateGraph``: checkpointed, repair-once, human-gated.

    START → load → query_all → fetch → draft ⟲ (one section per step) → check

    check ─┬→ repair → check                    (unsupported numbers and repairs_left > 0)
           └→ gate ─┬→ render → publish → END   (approve / --no-gate)
                    └→ reject → END

* ``load`` validates the YAML spec (single-SELECT SQL only), hashes its bytes (the spec
  version) and fixes ``generated_at``. For a report skill (``skill=...``, ADR-0017) it loads
  the skill folder instead: the same ``ReportSpec``, the skill's version (a hash of every file
  in the folder) and its extra checks. Either way the result is kept in the checkpoint, so a
  resumed run uses what was loaded at the start, even if the files changed since.
* ``query_all`` runs every section's SQL against a read-only SQLite URI.
* ``fetch`` calls the forecast tool of every section that has a ``source`` instead of SQL
  (ADR-0013). Its table becomes the same columns, rows and facts a query gives. A refusal or
  a server failure marks that one section "forecast unavailable"; it is not drafted, and the
  rest of the report goes on.
* ``draft`` makes one structured provider call for the next undrafted section and loops.
  One section per super-step means each finished section is checkpointed: a crash on
  section 3 resumes at section 3, not at section 1.
* ``check`` is deterministic: every number in the text must match one of that section's facts.
  Then a skill's own rules run (``skill_checks.py``); their problems join the same list.
* ``repair`` re-drafts only the failing sections, once, with the unsupported list in the prompt.
* ``gate`` calls ``interrupt()`` with a preview, who started the run, and whatever is still
  unsupported; nothing is written until an approver resumes it through
  ``approval.decide`` (the only door, ADR-0024). ``no_gate=True`` skips the pause and
  auto-publishes; anything still unsupported is published as ``[unverified]``.
* ``render`` replaces any number still unsupported with ``[unverified]`` and records it;
  ``publish`` writes ``reports/<skill or spec>/<thread>.md`` and the same report as a
  self-contained ``.html`` page (tiles, charts, tables) through the blob store (a local
  folder or S3), and one ``audit`` row on the state store.
* ``reject`` writes one ``audit`` row with ``decision="rejected"`` and no file.
* When a person decided (not ``--no-gate``), ``publish`` and ``reject`` also write one
  ``gate_review`` record: per section, the draft, the published text, and any edit with its
  reason (``reviews.py``, ADR-0027). An approver's edit arrives with the answer; the gate
  re-checks the edited text with the same checker before it replaces the draft.

State is plain JSON, so any checkpointer round-trips it. The provider, the state store and
the blob store are not checkpointed: nodes open them from the URLs in the state
(``state_store``, ``blob_store``) unless objects are injected into ``build_graph`` (tests).

With tracing on (``tracing``, ADR-0037), every node but the gate is a span and ``check`` is a
``guardrail`` span. The gate is left out: its ``interrupt()`` ends the process step, and the
run's root span records whether the report paused, published or was rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, interrupt

from agentic_reporting.agents.report.approval import APPROVER, SCHEDULER
from agentic_reporting.agents.report.draft import Repair, draft_section
from agentic_reporting.agents.report.render import render
from agentic_reporting.agents.report.skill_checks import SkillChecks, skill_problems
from agentic_reporting.core import audit, tracing
from agentic_reporting.core.blobs import DEFAULT_ROOT, BlobStore, LocalBlobs, check_key, open_blobs
from agentic_reporting.core.check import RowText, check_section, row_labels
from agentic_reporting.core.identity import valid_user_id
from agentic_reporting.core.store import StateStore, open_store
from agentic_reporting.data.forecast_source import fetch_section
from agentic_reporting.data.query import run_query
from agentic_reporting.data.spec import load_spec, spec_version

DEFAULT_OUT = str(DEFAULT_ROOT)     # the local blob folder when no blob store URL is given
REPAIRS = 1


class ReportState(TypedDict, total=False):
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


def make_provider(name: str | None) -> Any:
    from agentic_reporting.core.providers import get_provider
    return get_provider(name or "fake")


# ------------------------------------------------------------------ nodes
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
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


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


def _citation_problems(c: dict[str, Any]) -> list[str]:
    return ([f"{t} (not cited)" for t in c.get("uncited", [])]
            + [f"citation {b} does not match its fact" for b in c.get("bad_citations", [])])


def _problems(c: dict[str, Any]) -> list[str]:
    """Everything a repair is told: numbers, citations, then the skill's own rules."""
    return [*c["unsupported"], *_citation_problems(c), *c.get("skill_problems", [])]


def repair_node(state: ReportState, provider: Any = None) -> dict[str, Any]:
    failing = {sid: _problems(c) for sid, c in state["checks"].items() if not c["ok"]}
    out = _draft_many(state, provider, list(failing), failing)
    out["repairs_left"] = state.get("repairs_left", 0) - 1
    out["repaired"] = [*state.get("repaired", []), *failing]
    return out


def unsupported_by_section(state: ReportState) -> dict[str, list[str]]:
    return {sid: c["unsupported"] for sid, c in state.get("checks", {}).items()
            if c["unsupported"]}


def failing_by_section(state: ReportState) -> dict[str, list[str]]:
    """Every reason a section fails: unsupported, uncited, or a citation that lies."""
    return {sid: _problems(c) for sid, c in state.get("checks", {}).items() if not c["ok"]}


def citation_problems_by_section(state: ReportState) -> dict[str, list[str]]:
    """Uncited numbers and citations that do not match their fact."""
    return {sid: p for sid, c in state.get("checks", {}).items() if (p := _citation_problems(c))}


def skill_problems_by_section(state: ReportState) -> dict[str, list[str]]:
    """The rules of a skill's checks.yaml that a section's text breaks (empty for a plain spec)."""
    return {sid: c["skill_problems"] for sid, c in state.get("checks", {}).items()
            if c.get("skill_problems")}


def warnings_by_section(state: ReportState) -> dict[str, list[str]]:
    """Attribution hints for the reviewer: true numbers whose column or row is not named."""
    return {sid: c["warnings"] for sid, c in state.get("checks", {}).items()
            if c.get("warnings")}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
                "decided_at": _now()}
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
           "decision_note": note, "decided_at": _now()}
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


def render_node(state: ReportState) -> dict[str, Any]:
    md, unverified, checked = render(state)
    return {"report_md": md, "unverified": unverified, "numbers_checked": checked}


def report_key(state: ReportState) -> str:
    """``reports/<skill or spec>/<thread>``: add ``.md`` or ``.html``. One file pair per run."""
    name = state.get("skill") or state["spec_name"]
    return f"reports/{name}/{state['thread']}"


def preview_key(thread: str) -> str:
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
        "published_path": published, "created_at": state.get("decided_at") or _now(),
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


def route_after_draft(state: ReportState) -> str:
    return "draft" if state.get("cursor", 0) < len(state["spec"]["sections"]) else "check"


def route_after_check(state: ReportState) -> str:
    if failing_by_section(state) and state.get("repairs_left", 0) > 0:
        return "repair"
    return "gate"


def route_after_gate(state: ReportState) -> str:
    return "reject" if state.get("approval") == "rejected" else "render"


# ------------------------------------------------------------------ trace summaries
# What a node's span shows: counts and ids, never the facts or the whole state.
def _query_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {sid: {"rows": len(q.get("rows") or []), "facts": len(q.get("facts") or [])}
            for sid, q in (out.get("queries") or {}).items()}


def _fetch_summary(out: dict[str, Any]) -> dict[str, Any]:
    failures = out.get("fetch_failures") or {}
    fetched = sorted(set(out.get("forecast_meta") or {}) | set(failures))
    return {sid: {"rows": len(out["queries"][sid]["rows"]), "failure": failures.get(sid)}
            for sid in fetched}


def _draft_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {"cursor": out.get("cursor"), "draft_failures": out.get("draft_failures") or {},
            "llm_calls": (out.get("budget") or {}).get("llm_calls"),
            "spent_usd": (out.get("budget") or {}).get("spent_usd")}


def _check_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {sid: {"ok": c.get("ok"), "numbers_checked": c.get("numbers_checked"),
                  "unsupported": c.get("unsupported")}
            for sid, c in (out.get("checks") or {}).items()}


# ------------------------------------------------------------------ build
# Transient provider errors (connection resets, SDK API errors) are retried; LangGraph's
# default retry_on skips ValueError / RuntimeError / OSError-style failures, and
# draft_section turns schema failures into a recorded section failure instead of raising.
DRAFT_RETRY = RetryPolicy(max_attempts=3, initial_interval=0.5)


def build_graph(checkpointer=None, provider: Any = None, store: StateStore | None = None,
                blobs: BlobStore | None = None):
    """Compile the report graph. ``checkpointer=None`` uses an in-memory saver (the gate's
    ``interrupt()`` needs one). ``provider`` injects a provider into draft/repair (tests).
    ``store`` / ``blobs`` inject the state store and the blob store; without them each run
    opens the ones its state names."""
    if checkpointer is None:
        from langgraph.checkpoint.memory import InMemorySaver
        checkpointer = InMemorySaver()

    provider = tracing.wrap(provider)

    def draft(state: ReportState) -> dict[str, Any]:
        return draft_node(state, provider)

    def repair(state: ReportState) -> dict[str, Any]:
        return repair_node(state, provider)

    def publish(state: ReportState) -> dict[str, Any]:
        return publish_node(state, store, blobs)

    def reject(state: ReportState) -> dict[str, Any]:
        return reject_node(state, store)

    t = tracing.traced_node
    g = StateGraph(ReportState)
    g.add_node("load", t("load", load_node))
    g.add_node("query_all", t("query_all", query_all_node, as_type="tool",
                              summary=_query_summary))
    g.add_node("fetch", t("fetch", fetch_node, as_type="tool", summary=_fetch_summary))
    g.add_node("draft", t("draft", draft, as_type="chain", summary=_draft_summary),
               retry_policy=DRAFT_RETRY)
    g.add_node("check", t("check", check_node, as_type="guardrail", summary=_check_summary))
    g.add_node("repair", t("repair", repair, as_type="chain",
                           summary=lambda o: {"repaired": o.get("repaired")}),
               retry_policy=DRAFT_RETRY)
    g.add_node("gate", gate_node)
    g.add_node("render", t("render", render_node,
                           summary=lambda o: {"numbers_checked": o.get("numbers_checked"),
                                              "unverified": len(o.get("unverified") or [])}))
    g.add_node("publish", t("publish", publish,
                            summary=lambda o: {"published_path": o.get("published_path")}))
    g.add_node("reject", t("reject", reject))

    g.add_edge(START, "load")
    g.add_edge("load", "query_all")
    g.add_edge("query_all", "fetch")
    g.add_edge("fetch", "draft")
    g.add_conditional_edges("draft", route_after_draft, ["draft", "check"])
    g.add_conditional_edges("check", route_after_check, ["repair", "gate"])
    g.add_edge("repair", "check")
    g.add_conditional_edges("gate", route_after_gate, ["render", "reject"])
    g.add_edge("render", "publish")
    g.add_edge("publish", END)
    g.add_edge("reject", END)
    return g.compile(checkpointer=checkpointer)


def config(thread: str) -> dict[str, Any]:
    """Run config for a thread. The draft loop is one step per section, so set an explicit
    recursion limit well above any reasonable section count. Explicit, because the library
    default changed across the pinned range (25 in early langgraph 1.0, 10,000+ from 1.1)."""
    return {"configurable": {"thread_id": thread}, "recursion_limit": 200}
