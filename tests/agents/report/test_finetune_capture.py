"""What the gate records for fine-tuning (ADR-0027): per section, the draft, the published
text, the edit and its reason. Offline: the fake provider and an in-memory store."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from langgraph.types import Command

from agentic_reporting.agents.report import reviews
from agentic_reporting.agents.report.approval import REASON_CODES, GateAnswer, check_edits, decide, is_paused
from agentic_reporting.agents.report.graph import ReportRequest, build_graph, config, initial_state
from agentic_reporting.agents.report.run import main as cli
from agentic_reporting.core import audit, feedback
from agentic_reporting.core.blobs import LocalBlobs
from agentic_reporting.core.identity import ORG, User
from agentic_reporting.core.providers.fake import FactsFakeProvider
from agentic_reporting.core.store import open_store, store_from_env
from agentic_reporting.core.store.memory import MemoryStore
from conftest import SALES_SPEC

ASHA = User("asha", roles={"approver"})
SHORT = "Revenue fell 9.8% to 111,850.2 this month."          # every number is a fact
INVENTED = "Revenue was 999,999.9 this month."                  # no fact says 999,999.9
D3_FIELDS = ("skill", "skill_version", "section_id", "instruction", "query", "draft_text",
             "published_text", "edited", "reason", "reviewer", "model", "decided_at",
             "report_month")


def paused(tmp_path, db, **kw):
    store, blobs = MemoryStore(), LocalBlobs(tmp_path / "blobs")
    graph = build_graph(provider=FactsFakeProvider(), store=store, blobs=blobs)
    request = ReportRequest(str(SALES_SPEC), db_path=str(db), thread="t", **kw)
    graph.invoke(initial_state(request), config("t"))
    return graph, store, blobs


def stored_reviews(store):
    """What the gate wrote: one record per decided report."""
    return [record for _, record in store.query(ORG, reviews.KIND)]


def test_an_unchanged_approval_records_every_section(tmp_path, sales_db):
    graph, store, _ = paused(tmp_path, sales_db)
    state = decide(graph, "t", ASHA, GateAnswer("approve"))
    [rec] = stored_reviews(store)
    rows = [{**rec, **section} for section in rec["sections"]]
    assert [r["section_id"] for r in rows] == [s["id"] for s in state["spec"]["sections"]]
    for r in rows:
        assert all(f in r for f in D3_FIELDS)
        assert r["edited"] is False and r["reason"] is None and r["draft_ok"] is True
        assert r["published_text"] == r["draft_text"] == state["drafts"][r["section_id"]]["text"]
        assert r["reviewer"] == "asha" and r["decision"] == "approved" and r["source"] == "gate"
        assert r["report_month"] == "2026-09" and r["model"] == "fake/facts-fake-1"
        assert r["query"]["facts"] and "columns" in r["query"]


def test_an_edit_is_published_rechecked_and_recorded(tmp_path, sales_db):
    graph, store, blobs = paused(tmp_path, sales_db)
    draft = graph.get_state(config("t")).values["drafts"]["summary"]["text"]
    edits = {"summary": {"text": SHORT, "reason": "too_long"}}
    state = decide(graph, "t", ASHA, GateAnswer("approve", edits=edits))
    assert SHORT in blobs.get("reports/sales_mbr/t.md").decode("utf-8")
    assert state["checks"]["summary"]["ok"] and state["unverified"] == []
    [row] = [s for s in stored_reviews(store)[0]["sections"] if s["section_id"] == "summary"]
    assert (row["edited"], row["reason"], row["draft_text"], row["published_text"]) == (
        True, "too_long", draft, SHORT)
    assert len(audit.recent(store)) == 1                       # still one audit row


@pytest.mark.parametrize("edits, decision, match", [
    ({"summary": {"text": INVENTED, "reason": "wording"}}, "approve", "not in the section's facts"),
    ({"summary": {"text": SHORT, "reason": "because"}}, "approve", "reason must be one of"),
    ({"nope": {"text": SHORT, "reason": "wording"}}, "approve", "no drafted section"),
    ({"summary": {"text": "  ", "reason": "wording"}}, "approve", "give the new text"),
    ({"summary": {"text": SHORT, "reason": "wording"}}, "reject", "go with an approval"),
])
def test_a_bad_edit_is_refused_and_the_run_stays_paused(tmp_path, sales_db, edits, decision, match):
    graph, store, blobs = paused(tmp_path, sales_db)
    with pytest.raises(ValueError, match=match):
        decide(graph, "t", ASHA, GateAnswer(decision, edits=edits))
    assert is_paused(graph.get_state(config("t")))
    assert stored_reviews(store) == [] and blobs.keys("reports/") == []
    assert decide(graph, "t", ASHA, GateAnswer("approve"))["approval"] == "approved"     # still decidable


def test_an_edit_equal_to_the_draft_is_an_unchanged_approval(tmp_path, sales_db):
    graph, _, _ = paused(tmp_path, sales_db)
    state = graph.get_state(config("t")).values
    same = {"summary": {"text": state["drafts"]["summary"]["text"] + "  ", "reason": "wording"}}
    assert check_edits(same, "approve", state) == {}


def test_a_rejection_is_recorded_with_nothing_published(tmp_path, sales_db):
    graph, store, _ = paused(tmp_path, sales_db)
    decide(graph, "t", ASHA, GateAnswer("reject", note="wrong month"))
    [rec] = stored_reviews(store)
    assert rec["decision"] == "rejected" and rec["note"] == "wrong month"
    assert all(s["published_text"] is None and not s["edited"] for s in rec["sections"])


def test_no_gate_runs_are_not_reviews(tmp_path, sales_db):
    _, store, _ = paused(tmp_path, sales_db, no_gate=True)
    assert len(audit.recent(store)) == 1 and stored_reviews(store) == []


def test_a_replay_writes_no_second_review(tmp_path, sales_db):
    graph, store, _ = paused(tmp_path, sales_db)
    state = decide(graph, "t", ASHA, GateAnswer("approve"))
    assert reviews.record(store, reviews.review_record(state, state["published_path"])) is False
    assert len(stored_reviews(store)) == 1


def test_the_gate_backstop_drops_malformed_edits(tmp_path, sales_db):
    """A resume that skipped ``decide``: an edit with a bad reason is ignored, not published."""
    graph, store, blobs = paused(tmp_path, sales_db)
    answer = {"decision": "approve", "by": "asha", "roles": ["approver"],
              "edits": {"summary": {"text": SHORT, "reason": "because"}}}
    graph.invoke(Command(resume=answer), config("t"))
    assert SHORT not in blobs.get("reports/sales_mbr/t.md").decode("utf-8")
    assert not any(s["edited"] for s in stored_reviews(store)[0]["sections"])


def test_the_gate_rechecks_an_edit_that_skipped_decide(tmp_path, sales_db):
    graph, _, blobs = paused(tmp_path, sales_db)
    answer = {"decision": "approve", "by": "asha", "roles": ["approver"],
              "edits": {"summary": {"text": INVENTED, "reason": "wording"}}}
    graph.invoke(Command(resume=answer), config("t"))
    md = blobs.get("reports/sales_mbr/t.md").decode("utf-8")
    assert "999,999.9" not in md and "[unverified]" in md


def test_export_writes_one_line_per_section(tmp_path, sales_db):
    graph, store, _ = paused(tmp_path, sales_db)
    decide(graph, "t", ASHA, GateAnswer("approve"))
    n = reviews.export(store, tmp_path / "reviews.jsonl")
    lines = (tmp_path / "reviews.jsonl").read_text(encoding="utf-8").splitlines()
    assert n == len(lines) == 4 and json.loads(lines[0])["thread"] == "t"


def test_report_month_reads_months_and_quarters():
    def state(rows):
        return {"spec": {"sections": [{"id": "a", "sql": "x"}, {"id": "f", "source": {}}]},
                "queries": {"a": {"rows": rows}, "f": {"rows": [["2014-02", 1]]}}}
    assert reviews.report_month(state([["2013-10"], ["2013-11-29"]])) == "2013-11"
    assert reviews.report_month(state([["Q3 2013", "2013-07-01"]])) == "2013-09"
    assert reviews.report_month(state([["North", 5]])) is None          # forecast rows skipped


def test_the_cli_writes_drafts_and_approves_with_an_edit(tmp_path, sales_db, capsys):
    cp = tmp_path / "state" / "cp.sqlite"
    base = ["--checkpoint-db", str(cp), "--thread", "t"]
    assert cli(["--spec", str(SALES_SPEC), "--db", str(sales_db), "--out", str(tmp_path / "out"),
                "--user", "ravi", *base], provider=FactsFakeProvider()) == 0
    assert cli(["--resume", *base, "--drafts-out", str(tmp_path / "d")]) == 0
    assert (tmp_path / "d" / "summary.txt").is_file()
    (tmp_path / "d" / "summary.txt").write_text(SHORT, encoding="utf-8")
    bad = ["--resume", *base, "--decision", "approve", "--role", "approver", "--user", "asha"]
    assert cli([*bad, "--edit", "summary", str(tmp_path / "d" / "summary.txt"), "nonsense"]) == 3
    assert "reason must be one of" in capsys.readouterr().err
    assert cli([*bad, "--edit", "summary", str(tmp_path / "d" / "summary.txt"), "too_long"]) == 0
    store = open_store(f"sqlite:///{(cp.parent / 'state.sqlite').as_posix()}")
    [row] = [s for s in stored_reviews(store)[0]["sections"] if s["edited"]]
    assert (row["section_id"], row["reason"], row["published_text"]) == ("summary", "too_long", SHORT)


def test_reason_codes_are_the_five_of_the_design():
    assert REASON_CODES == ("wrong_fact", "wrong_emphasis", "wording", "hedging", "too_long", "missing_point")


def test_a_review_is_told_as_feedback_without_its_texts(tmp_path, sales_db, monkeypatch):
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'feedback.sqlite').as_posix()}")
    graph, store, _ = paused(tmp_path, sales_db)
    decide(graph, "t", ASHA, GateAnswer("approve", edits={"summary": {"text": SHORT, "reason": "too_long"}}))
    kept = feedback.of_day(store_from_env(), datetime.now(UTC).date())
    assert sorted((r.signal, r.reason) for r in kept) == [("approve", None), ("edit", "too_long")]
    assert {(r.agent, r.by, r.subject.id, r.prompt.name, r.model) for r in kept} == {
        ("report", "u:asha", "t", "draft", "facts-fake-1")}
    assert reviews.record(store, stored_reviews(store)[0]) is False       # a replay tells nothing new
    assert sum(row.count for row in feedback.week_counts()) == 2
