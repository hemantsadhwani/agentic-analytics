"""The report graph end to end: pause at the gate, approve/reject, audit, repair, budget."""

from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from agentic_reporting.agents.report.approval import GateAnswer, decide  # noqa: E402
from agentic_reporting.agents.report.graph import ReportRequest, build_graph, config, initial_state  # noqa: E402
from agentic_reporting.core import audit  # noqa: E402
from agentic_reporting.core.identity import User  # noqa: E402
from agentic_reporting.core.providers.fake import (  # noqa: E402
    FABRICATED,
    FabricatingProvider,
    FactsFakeProvider,
)
from agentic_reporting.core.store import open_store  # noqa: E402
from conftest import OPS_SPEC, SALES_SPEC  # noqa: E402


def approver(name: str) -> User:
    return User(name, roles={"approver"})


def _start(tmp_path, db, provider, spec=SALES_SPEC, thread="t", **kw):
    """Run to the gate (or to the end with no_gate). Returns the graph and the audit's store."""
    graph = build_graph(provider=provider)
    url = f"sqlite:///{tmp_path / 'state.sqlite'}"
    request = ReportRequest(str(spec), db_path=str(db), out_dir=str(tmp_path / "out"),
                            provider=provider.name, thread=thread, state_store=url,
                            **kw)
    graph.invoke(initial_state(request), config(thread))
    return graph, open_store(url)


def _report(tmp_path, state, ext=".md"):
    return tmp_path / "out" / "reports" / state["spec_name"] / f"{state['thread']}{ext}"


def test_pauses_at_gate_and_writes_nothing(tmp_path, sales_db):
    graph, store = _start(tmp_path, sales_db, FactsFakeProvider())
    snap = graph.get_state(config("t"))
    assert snap.next == ("gate",)
    payload = snap.tasks[0].interrupts[0].value
    assert payload["question"] == "publish?" and payload["unsupported"] == {}
    assert payload["started_by"] == "scheduler" and payload["thread"] == "t"
    assert "## Revenue by region" in payload["report_preview"]
    assert not (tmp_path / "out").exists()
    assert audit.recent(store) == []


def test_approve_publishes_file_and_one_audit_row(tmp_path, sales_db):
    graph, store = _start(tmp_path, sales_db, FactsFakeProvider())
    state = decide(graph, "t", approver("alice"), GateAnswer("approve"))
    path = _report(tmp_path, state)
    assert state["published_path"] == str(path.resolve()) and path.is_file()
    assert _report(tmp_path, state, ".html").is_file()
    md = path.read_text(encoding="utf-8")
    assert "0 unverified" in md and "decision `approved` by `alice`" in md
    assert f"sha256:{state['spec_version'][:12]}" in md
    rows = audit.recent(store)
    assert len(rows) == 1
    r = rows[0]
    assert (r["thread"], r["decision"], r["decided_by"], r["provider"], r["model"]) == \
        ("t", "approved", "alice", "fake", "facts-fake-1")
    assert r["started_by"] == "scheduler" and r["published_path"] == state["published_path"]
    assert r["sections"] == 4 and r["unverified"] == 0 and r["numbers_checked"] > 20
    assert r["spec_version"] == state["spec_version"] and r["llm_calls"] == 4


def test_reject_writes_no_file_and_one_audit_row(tmp_path, ops_db):
    graph, store = _start(tmp_path, ops_db, FactsFakeProvider(), spec=OPS_SPEC)
    state = decide(graph, "t", approver("bob"), GateAnswer("reject"))
    assert state["approval"] == "rejected" and state.get("published_path") is None
    assert not (tmp_path / "out").exists()
    rows = audit.recent(store)
    assert [(r["decision"], r["decided_by"], r["published_path"]) for r in rows] == \
        [("rejected", "bob", None)]


def test_audit_insert_is_idempotent_per_thread(tmp_path):
    store = open_store(f"sqlite:///{tmp_path / 'a.sqlite'}")
    row = {"thread": "x", "spec": "s", "spec_version": "v", "provider": "fake", "model": "m",
           "usd": 0.0, "llm_calls": 1, "sections": 1, "numbers_checked": 1, "unverified": 0,
           "decision": "approved", "started_by": "s", "decided_by": "a", "published_path": None,
           "created_at": "2026-12-05T10:00:00+00:00"}
    assert audit.record(store, row) is True
    assert audit.record(store, row) is False     # a replay adds nothing
    assert len(audit.recent(store)) == 1


def test_repair_clears_a_fabricated_number(tmp_path, sales_db):
    provider = FabricatingProvider(repairable=True)
    graph, _ = _start(tmp_path, sales_db, provider)
    payload = graph.get_state(config("t")).tasks[0].interrupts[0].value
    assert payload["unsupported"] == {}                  # the repair already fixed it
    state = graph.get_state(config("t")).values
    assert sorted(state["repaired"]) == sorted(s["id"] for s in state["spec"]["sections"])
    assert len(provider.calls) == 8                      # 4 drafts + 4 repairs
    assert "REPAIR:" in provider.calls[-1]["messages"][-1]["content"]
    assert FABRICATED in provider.calls[-1]["messages"][-1]["content"]   # quoted back


def test_persistent_fabrication_is_published_as_unverified(tmp_path, sales_db):
    graph, store = _start(tmp_path, sales_db, FabricatingProvider(), no_gate=True)
    state = graph.get_state(config("t")).values
    md = _report(tmp_path, state).read_text(encoding="utf-8")
    assert FABRICATED not in md and md.count("[unverified]") >= 4
    assert len(state["unverified"]) == 4 and state["approval"] == "auto (--no-gate)"
    assert audit.recent(store)[0]["unverified"] == 4


def test_gate_shows_unsupported_when_repair_is_exhausted(tmp_path, sales_db):
    graph, _ = _start(tmp_path, sales_db, FabricatingProvider())
    payload = graph.get_state(config("t")).tasks[0].interrupts[0].value
    assert set(payload["unsupported"]) == {"summary", "revenue_by_region", "top_products",
                                           "month_on_month"}
    assert all(v == ["987,654.3"] for v in payload["unsupported"].values())


def test_budget_stops_drafting_and_says_so(tmp_path, sales_db):
    provider = FactsFakeProvider()
    graph, _ = _start(tmp_path, sales_db, provider, max_llm_calls=2)
    state = graph.get_state(config("t")).values
    assert len(provider.calls) == 2 and state["stop_reason"] == "budget"
    assert set(state["draft_failures"]) == {"top_products", "month_on_month"}
    assert all(v.startswith("budget exhausted") for v in state["draft_failures"].values())
