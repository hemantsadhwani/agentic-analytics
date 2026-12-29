"""Report runs are shared records, guarded by a role (ADR-0024).

Who may decide, the four-eyes rule, who started and who decided in the audit row, the audit
on every state store, publishing through a local folder and S3, and the DynamoDB
checkpointer surviving a pause between two "processes". All offline: AWS is ``moto``.
"""

from __future__ import annotations

import time

import pytest

pytest.importorskip("langgraph")

from langgraph.types import Command  # noqa: E402

from agentic_reporting.agents.report.approval import (  # noqa: E402
    SCHEDULER,
    GateAnswer,
    NotAllowed,
    NotPaused,
    check_decision,
    decide,
    is_paused,
)
from agentic_reporting.agents.report.checkpoint import checkpointer_for, table_definition  # noqa: E402
from agentic_reporting.agents.report.graph import (  # noqa: E402
    ReportRequest,
    build_graph,
    config,
    initial_state,
    publish_node,
    write_preview,
)
from agentic_reporting.core import audit  # noqa: E402
from agentic_reporting.core.blobs import LocalBlobs, S3Blobs  # noqa: E402
from agentic_reporting.core.identity import User  # noqa: E402
from agentic_reporting.core.providers.fake import FactsFakeProvider  # noqa: E402
from agentic_reporting.core.store import PutOptions, open_store  # noqa: E402
from agentic_reporting.core.store.memory import MemoryStore  # noqa: E402
from conftest import SALES_SPEC  # noqa: E402

ALICE = User("alice", roles={"approver"})
BOB = User("bob", roles={"approver"})
EVE = User("eve")                                   # signed in, but not an approver


@pytest.fixture
def aws(monkeypatch):
    """Fake credentials and region, and moto's mock on: a real AWS call is impossible."""
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        yield


def _paused_run(tmp_path, db, *, store=None, blobs=None, started_by=SCHEDULER, thread="t",
                checkpointer=None, provider=None, **kw):
    """A run paused at the gate. Returns (graph, store, blobs)."""
    store = store if store is not None else MemoryStore()
    blobs = blobs if blobs is not None else LocalBlobs(tmp_path / "blobs")
    graph = build_graph(checkpointer, provider=provider or FactsFakeProvider(), store=store,
                        blobs=blobs)
    request = ReportRequest(str(SALES_SPEC), db_path=str(db), thread=thread,
                            started_by=started_by, **kw)
    graph.invoke(initial_state(request), config(thread))
    return graph, store, blobs


# ------------------------------------------------------------------ the approver role
def test_a_user_without_the_role_is_refused_and_nothing_happens(tmp_path, sales_db):
    graph, store, blobs = _paused_run(tmp_path, sales_db)
    for decision in ("approve", "reject"):
        with pytest.raises(NotAllowed, match="'approver' role"):
            decide(graph, "t", EVE, GateAnswer(decision))
    assert blobs.keys("reports/") == [] and audit.recent(store) == []
    assert is_paused(graph.get_state(config("t")))          # the refusal did not touch the run
    state = decide(graph, "t", ALICE, GateAnswer("approve"))             # an approver still can
    assert state["approval"] == "approved" and blobs.keys("reports/")


def test_not_allowed_is_a_permission_error_and_bad_input_is_not():
    assert issubclass(NotAllowed, PermissionError)
    with pytest.raises(ValueError, match="approve' or 'reject"):
        check_decision(ALICE, "publish", "x")


def test_decide_needs_a_paused_thread(tmp_path, sales_db):
    graph, _, _ = _paused_run(tmp_path, sales_db, no_gate=True)
    with pytest.raises(NotPaused, match="not paused"):
        decide(graph, "t", ALICE, GateAnswer("approve"))
    with pytest.raises(NotPaused, match="no thread"):
        decide(graph, "nope", ALICE, GateAnswer("approve"))


# ------------------------------------------------------------------ four eyes
def test_four_eyes_off_by_default_the_starter_may_approve(tmp_path, sales_db):
    graph, store, _ = _paused_run(tmp_path, sales_db, started_by="alice")
    assert decide(graph, "t", ALICE, GateAnswer("approve"))["approval"] == "approved"


def test_four_eyes_on_the_starter_may_reject_but_not_approve(tmp_path, sales_db):
    graph, store, _ = _paused_run(tmp_path, sales_db, started_by="alice")
    with pytest.raises(NotAllowed, match="four-eyes"):
        decide(graph, "t", ALICE, GateAnswer("approve"), four_eyes=True)
    assert audit.recent(store) == []
    graph2, store2, _ = _paused_run(tmp_path / "2", sales_db, started_by="alice")
    assert decide(graph2, "t", ALICE, GateAnswer("reject"), four_eyes=True)["approval"] == "rejected"
    assert decide(graph, "t", BOB, GateAnswer("approve"), four_eyes=True)["approval"] == "approved"
    [row] = audit.recent(store)
    assert (row["started_by"], row["decided_by"]) == ("alice", "bob")


def test_four_eyes_from_the_environment(tmp_path, sales_db, monkeypatch):
    graph, _, _ = _paused_run(tmp_path, sales_db, started_by="alice")
    monkeypatch.setenv("REPORT_FOUR_EYES", "1")
    with pytest.raises(NotAllowed, match="four-eyes"):
        decide(graph, "t", ALICE, GateAnswer("approve"))
    assert decide(graph, "t", ALICE, GateAnswer("approve"), four_eyes=False)["approval"] == "approved"


# ------------------------------------------------------------------ who, recorded
def test_decided_by_comes_from_the_user_never_the_environment(tmp_path, sales_db, monkeypatch):
    monkeypatch.setenv("REPORT_APPROVER", "mallory")
    monkeypatch.setenv("REPORT_USER", "mallory")
    graph, store, _ = _paused_run(tmp_path, sales_db)
    state = decide(graph, "t", ALICE, GateAnswer("approve", note="  checked the totals "))
    [row] = audit.recent(store)
    assert state["decided_by"] == row["decided_by"] == "alice"
    assert row["note"] == "checked the totals"


def test_started_by_is_in_the_gate_payload_and_the_audit_row(tmp_path, sales_db):
    graph, store, _ = _paused_run(tmp_path, sales_db, started_by="ravi")
    payload = graph.get_state(config("t")).tasks[0].interrupts[0].value
    assert payload["started_by"] == "ravi"
    decide(graph, "t", ALICE, GateAnswer("reject"))
    assert audit.find(store, "t")["started_by"] == "ravi"
    with pytest.raises(ValueError, match="started_by"):
        initial_state(ReportRequest(str(SALES_SPEC), started_by="system:scheduler"))


def test_a_resume_that_skips_decide_can_never_publish(tmp_path, sales_db):
    """The gate fails closed: no user id or no approver role in the answer = rejected."""
    for answer in ("approve", {"decision": "approve", "by": "x"},
                   {"decision": "approve", "by": "a:b", "roles": ["approver"]}):
        graph, store, blobs = _paused_run(tmp_path / str(len(str(answer))), sales_db)
        graph.invoke(Command(resume=answer), config("t"))
        state = graph.get_state(config("t")).values
        assert state["approval"] == "rejected" and blobs.keys("reports/") == []
        assert audit.find(store, "t")["decision"] == "rejected"


# ------------------------------------------------------------------ the audit on every store
@pytest.fixture(params=["memory", "sqlite", "dynamodb"])
def any_store(request, tmp_path):
    if request.param == "memory":
        return MemoryStore()
    if request.param == "sqlite":
        return open_store(f"sqlite:///{tmp_path / 'state.sqlite'}")
    request.getfixturevalue("aws")
    import boto3

    from agentic_reporting.core.store.dynamodb import DynamoStore
    from agentic_reporting.core.store.dynamodb import table_definition as state_table
    boto3.client("dynamodb").create_table(**state_table("state"))
    return DynamoStore("state")


def _row(thread: str, at: str) -> dict:
    return {"thread": thread, "spec": "s", "spec_version": "v", "provider": "fake", "model": "m",
            "usd": 0.0, "llm_calls": 1, "sections": 1, "numbers_checked": 1, "unverified": 0,
            "decision": "approved", "started_by": "ravi", "decided_by": "alice",
            "published_path": None, "created_at": at}


def test_audit_on_every_store_newest_first_and_no_second_row(any_store):
    assert audit.record(any_store, _row("b-run", "2026-12-05T10:00:00+00:00")) is True
    assert audit.record(any_store, _row("a-run", "2026-12-05T11:00:00+00:00")) is True
    assert audit.record(any_store, _row("c-run", "2026-12-05T09:00:00+00:00")) is True
    assert audit.record(any_store, _row("b-run", "2026-12-05T12:00:00+00:00")) is False   # replay
    assert [r["thread"] for r in audit.recent(any_store)] == ["a-run", "b-run", "c-run"]
    assert audit.find(any_store, "b-run")["created_at"] == "2026-12-05T10:00:00+00:00"
    assert [r["thread"] for r in audit.recent(any_store, limit=1)] == ["a-run"]
    with pytest.raises(ValueError, match="missing"):
        audit.record(any_store, {"thread": "x"})


def test_a_replay_heals_a_missing_time_index_item():
    """A crash between the row and its time-index item: the replay adds the index item."""
    store = MemoryStore()
    row = _row("x", "2026-12-05T10:00:00+00:00")
    store.put("org", "audit", "x", {**row, "note": ""}, PutOptions(create_only=True))   # crash right here
    assert audit.recent(store) == []
    assert audit.record(store, {**row, "created_at": "2026-12-05T13:00:00+00:00"}) is False
    assert [k for k, _ in store.query("org", "audit_time")] == ["2026-12-05T10:00:00+00:00|x"]
    assert [r["thread"] for r in audit.recent(store)] == ["x"]


def test_a_replayed_publish_writes_no_second_row(tmp_path, sales_db):
    graph, store, blobs = _paused_run(tmp_path, sales_db)
    state = decide(graph, "t", ALICE, GateAnswer("approve"))
    publish_node(state, store, blobs)                         # LangGraph replays after a crash
    assert len(audit.recent(store)) == 1
    assert len(store.query("org", "audit_time")) == 1         # the time index too


def test_a_full_run_on_dynamodb_state(tmp_path, sales_db, aws):
    import boto3

    from agentic_reporting.core.store.dynamodb import DynamoStore
    from agentic_reporting.core.store.dynamodb import table_definition as state_table
    boto3.client("dynamodb").create_table(**state_table("state"))
    graph, store, _ = _paused_run(tmp_path, sales_db, store=DynamoStore("state"))
    decide(graph, "t", ALICE, GateAnswer("approve"))
    assert [r["decided_by"] for r in audit.recent(DynamoStore("state"))] == ["alice"]


# ------------------------------------------------------------------ reports through the blob store
def test_publish_to_a_local_folder(tmp_path, sales_db):
    graph, _, blobs = _paused_run(tmp_path, sales_db)
    write_preview(graph.get_state(config("t")).values, blobs)
    state = decide(graph, "t", ALICE, GateAnswer("approve"))
    assert blobs.keys() == ["previews/t.html", "reports/sales_mbr/t.html", "reports/sales_mbr/t.md"]
    assert state["published_path"] == str((tmp_path / "blobs" / "reports" / "sales_mbr" / "t.md").resolve())


def test_publish_to_s3(tmp_path, sales_db, aws):
    import boto3
    boto3.client("s3").create_bucket(Bucket="reports-bucket")
    store = MemoryStore()
    graph = build_graph(provider=FactsFakeProvider(), store=store)   # blobs opened from the URL
    request = ReportRequest(str(SALES_SPEC), db_path=str(sales_db), thread="t",
                            blob_store="s3://reports-bucket/dev")
    graph.invoke(initial_state(request), config("t"))
    preview = write_preview(graph.get_state(config("t")).values)
    assert preview == "s3://reports-bucket/dev/previews/t.html"
    state = decide(graph, "t", ALICE, GateAnswer("approve"))
    assert state["published_path"] == "s3://reports-bucket/dev/reports/sales_mbr/t.md"
    assert audit.find(store, "t")["published_path"] == state["published_path"]
    s3 = S3Blobs("reports-bucket", "dev")
    assert "decision `approved` by `alice`" in s3.get("reports/sales_mbr/t.md").decode("utf-8")
    assert s3.exists("reports/sales_mbr/t.html")
    assert not (tmp_path / "blobs").exists()


def test_a_bad_thread_id_is_refused_before_anything_runs():
    for bad in ("a/b", "has space", "..", "x" * 129):
        with pytest.raises(ValueError, match="bad thread id"):
            initial_state(ReportRequest(str(SALES_SPEC), thread=bad))


# ------------------------------------------------------------------ the DynamoDB checkpointer
@pytest.fixture
def checkpoint_table(aws):
    pytest.importorskip("langgraph_checkpoint_aws",
                        reason="langgraph-checkpoint-aws not installed (pip install -e '.[aws]')")
    import boto3
    boto3.client("dynamodb").create_table(**table_definition("report-checkpoints"))
    return "dynamodb://report-checkpoints"


def test_dynamodb_checkpoint_survives_the_pause_between_two_processes(tmp_path, sales_db,
                                                                       checkpoint_table):
    """Call 1 runs to the gate. Call 2 is a new saver and a new graph (a new Lambda call)."""
    store, blobs = MemoryStore(), LocalBlobs(tmp_path / "blobs")
    _paused_run(tmp_path, sales_db, store=store, blobs=blobs, started_by="ravi",
                checkpointer=checkpointer_for(checkpoint_table))

    import boto3
    items = boto3.client("dynamodb").scan(TableName="report-checkpoints")["Items"]
    days = [(int(i["ttl"]["N"]) - time.time()) / 86400 for i in items]
    assert items and all(89.9 < d <= 90 for d in days)      # every item says when it may be deleted

    later = build_graph(checkpointer_for(checkpoint_table), provider=FactsFakeProvider(),
                        store=store, blobs=blobs)
    assert is_paused(later.get_state(config("t")))
    state = decide(later, "t", ALICE, GateAnswer("approve"))
    assert state["approval"] == "approved" and blobs.exists("reports/sales_mbr/t.md")
    assert audit.find(store, "t")["started_by"] == "ravi"


class CrashOnSecondCall(FactsFakeProvider):
    def complete(self, **kw):
        if len(self.calls) == 1 and not getattr(self, "crashed", False):
            self.crashed = True
            raise RuntimeError("simulated crash on section 2")
        return super().complete(**kw)


def test_dynamodb_checkpoint_resumes_after_a_crash(tmp_path, sales_db, checkpoint_table):
    provider = CrashOnSecondCall()
    first = build_graph(checkpointer_for(checkpoint_table), provider=provider)
    request = ReportRequest(str(SALES_SPEC), db_path=str(sales_db), thread="c", out_dir=str(tmp_path / "out"))
    with pytest.raises(RuntimeError, match="simulated crash"):
        for _ in first.stream(initial_state(request), config("c"), durability="sync"):
            pass
    assert len(provider.calls) == 1                          # section 1 drafted and saved

    again = build_graph(checkpointer_for(checkpoint_table), provider=provider)
    assert again.get_state(config("c")).next == ("draft",)
    for _ in again.stream(None, config("c"), durability="sync"):
        pass
    assert is_paused(again.get_state(config("c")))
    assert len(provider.calls) == 4                          # section 1 was NOT re-drafted


def test_the_cli_on_a_dynamodb_checkpoint(tmp_path, sales_db, checkpoint_table, monkeypatch, capsys):
    """Start, refuse, approve and list, each a separate main() call, state in DynamoDB."""
    from agentic_reporting.agents.report.run import REFUSED, main
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{tmp_path / 'state.sqlite'}")
    cp = ["--checkpoint-db", checkpoint_table, "--out", str(tmp_path / "out")]
    assert main(["--spec", str(SALES_SPEC), "--db", str(sales_db), "--thread", "k1",
                 "--user", "ravi", *cp]) == 0
    assert f"--checkpoint-db {checkpoint_table}" in capsys.readouterr().out
    assert main(["--resume", "--thread", "k1", "--decision", "approve", "--user", "ravi",
                 *cp]) == REFUSED
    assert main(["--resume", "--thread", "k1", "--decision", "approve", "--user", "asha",
                 "--role", "approver", *cp]) == 0
    assert main(["--list", *cp]) == 0
    out = capsys.readouterr().out
    assert "started by ravi" in out and "decided by asha" in out
    assert "this checkpointer cannot list all threads" in out


def test_langgraph_keeps_the_first_resume_value():
    """Why decide() checks BEFORE resuming: a node that raises on a bad answer leaves the
    thread stuck, because every later resume replays the first answer (langgraph 1.2.x)."""
    from typing import TypedDict

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    class S(TypedDict, total=False):
        ok: str

    def gate(_: S) -> dict:
        answer = interrupt("publish?")
        if answer != "good":
            raise PermissionError(f"refused {answer}")
        return {"ok": answer}

    g = StateGraph(S)
    g.add_node("gate", gate)
    g.add_edge(START, "gate")
    g.add_edge("gate", END)
    app = g.compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "1"}}
    app.invoke({}, cfg)
    with pytest.raises(PermissionError, match="refused bad"):
        app.invoke(Command(resume="bad"), cfg)
    with pytest.raises(PermissionError, match="refused bad"):      # "good" is never seen
        app.invoke(Command(resume="good"), cfg)


def test_checkpointer_for_sqlite_and_bad_urls(tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver
    assert isinstance(checkpointer_for(tmp_path / "a.sqlite"), SqliteSaver)
    assert isinstance(checkpointer_for(f"sqlite:///{tmp_path / 'b.sqlite'}"), SqliteSaver)
    assert (tmp_path / "b.sqlite").is_file()
    for bad in ("dynamodb://", "dynamodb://a/b"):
        with pytest.raises(ValueError, match="dynamodb://<table>"):
            checkpointer_for(bad)


@pytest.mark.parametrize("url", ["postgresql://db/runs", "redis://db"])
def test_a_checkpoint_address_nobody_built_is_refused(url):
    with pytest.raises(ValueError, match="unknown checkpoint URL"):        # never taken as a file name
        checkpointer_for(url)
