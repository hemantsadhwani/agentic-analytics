"""One user's turn (session.ask_as): limits, threads, memory, rewrites, audit, isolation.

The isolation tests run two users, asha and ravi, against one store, and check that nothing
of one reaches the other: threads, saved terms, default scope, limits, memory listings and
"forget everything".
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from session_helpers import BOOK, Q_CANADA, book_sql, make_db, make_deps, rows_of

from agentic_reporting.agents.sales_chat import chat, memory, session
from agentic_reporting.agents.sales_chat.chat import wiring
from agentic_reporting.agents.sales_chat.session import (
    NO_THREAD,
    Limits,
    ask_as,
    get_thread,
    remembered,
    threads,
    turn,
    turn_key,
)
from agentic_reporting.core.identity import User
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.data.embeddings import FakeEmbedder

ASHA, RAVI = User("asha"), User("ravi")
BIKE = "Mountain-200 Black, 38"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return make_db(tmp_path)


# --- a conversation ------------------------------------------------------------------------

def test_a_follow_up_is_asked_as_a_visible_standalone_question(db: Path) -> None:
    deps = make_deps(db)
    t1 = ask_as(ASHA, Q_CANADA, deps)
    assert (t1.status, t1.turn, t1.standalone, t1.rewrites) == ("answered", 1, Q_CANADA, [])
    assert t1.answer.rows == rows_of(Q_CANADA, db)
    t2 = ask_as(ASHA, "and France?", deps, thread=t1.thread)
    want = "What were internet sales in France in 2013?"
    assert (t2.status, t2.thread, t2.turn, t2.standalone) == ("answered", t1.thread, 2, want)
    assert t2.answer.rows == rows_of(want, db)
    assert t2.answer.assumptions[0] == f'Read as: "{want}"'
    assert t2.answer.assumptions[1].startswith("Carried over your last question")


def test_turns_are_stored_small(db: Path) -> None:
    deps = make_deps(db)
    t = ask_as(ASHA, Q_CANADA, deps)
    thread = deps.store.get("u:asha", "thread", t.thread)
    assert thread["turns"] == 1 and thread["title"] == Q_CANADA
    body = deps.store.get("u:asha", "turn", f"{t.thread}.0001")
    assert body["standalone"] == Q_CANADA and body["status"] == "answered"
    assert body["sql_sha256"] == hashlib.sha256(t.answer.sql.encode()).hexdigest()
    assert "rows" not in body and "sql" not in body


def test_a_thread_is_capped(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(turn, "MAX_TURNS", 2)
    deps = make_deps(db)
    t = ask_as(ASHA, Q_CANADA, deps)
    ask_as(ASHA, "and France?", deps, thread=t.thread)
    t3 = ask_as(ASHA, "and Canada?", deps, thread=t.thread)
    assert t3.status == "refused" and "start a new thread" in t3.answer.text


def test_the_audit_line_names_user_thread_turn_and_message(db: Path, tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    deps = make_deps(db, audit=log)
    t = ask_as(ASHA, Q_CANADA, deps)
    ask_as(ASHA, "and France?", deps, thread=t.thread)
    ask_as(ASHA, "remember that MB38 means " + BIKE, deps, thread=t.thread)
    lines = log.read_text(encoding="utf-8").splitlines()
    recs = [json.loads(x) for x in lines]
    assert [(r["user"], r["thread"], r["turn"]) for r in recs] == [
        ("asha", t.thread, 1), ("asha", t.thread, 2), ("asha", t.thread, 3)]
    assert recs[1]["message"] == "and France?"
    assert recs[1]["question"] == "What were internet sales in France in 2013?"
    assert recs[0]["prev"] == "0" * 64          # the hash chain is intact
    for a, b in zip(lines, recs[1:], strict=False):
        assert b["prev"] == hashlib.sha256(a.encode()).hexdigest()


# --- memory commands never reach the pipeline ----------------------------------------------

def test_memory_commands_make_no_model_call(db: Path) -> None:
    sql = book_sql()
    deps = make_deps(db, sql=sql)
    t = ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    for m in ("what do you remember?", "set my default to Canada", "clear my default",
              "forget MB38", "forget everything"):
        r = ask_as(ASHA, m, deps, thread=t.thread)
        assert r.answer.route == "memory" and r.standalone == m
    assert sql.calls == []


def test_a_command_turn_is_never_carried_over(db: Path) -> None:
    deps = make_deps(db)
    t = ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    r = ask_as(ASHA, "and France?", deps, thread=t.thread)
    assert r.standalone == "and France?" and r.rewrites == [] and r.status != "answered"


def test_a_normal_question_writes_no_memory(db: Path) -> None:
    deps = make_deps(db)
    t = ask_as(ASHA, Q_CANADA, deps)
    ask_as(ASHA, "and France?", deps, thread=t.thread)
    for kind in ("term", "pref", "asked"):
        assert deps.store.query("u:asha", kind) == []


def test_a_saved_term_and_a_default_scope_in_a_turn(db: Path) -> None:
    deps = make_deps(db)
    t = ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    r = ask_as(ASHA, "What were internet sales of mb38 in 2013?", deps, thread=t.thread)
    want = f"What were internet sales of {BIKE} in 2013?"
    assert (r.status, r.standalone, r.memory_used) == ("answered", want, ["term:mb38"])
    assert r.rewrites == [f"Used your saved term: MB38 = {BIKE}"]
    ask_as(ASHA, "set my default territory to Canada", deps, thread=t.thread)
    r = ask_as(ASHA, "What were internet sales in 2013?", deps, thread=t.thread)
    assert r.standalone == "What were internet sales in 2013, for Canada?"
    assert r.answer.rows == rows_of("What were internet sales in 2013, for Canada?", db)
    assert r.memory_used == ["pref:default_scope"]


def test_forget_everything_asks_then_deletes(db: Path) -> None:
    deps = make_deps(db)
    old = ask_as(ASHA, Q_CANADA, deps).thread
    t = ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    ask_as(ASHA, "set my default to Canada", deps, thread=t.thread)
    r = ask_as(ASHA, "forget everything", deps, thread=t.thread)
    assert r.status == "clarify" and deps.store.get("u:asha", "term", "mb38")
    r = ask_as(ASHA, "yes", deps, thread=t.thread)
    assert r.status == "answered" and r.answer.text.startswith("Done.")
    assert deps.store.query("u:asha", "term") == [] and deps.store.query("u:asha", "pref") == []
    assert deps.store.get("u:asha", "thread", old) is None
    assert deps.store.get("u:asha", "thread", t.thread) is not None


@pytest.mark.parametrize("kept", [(), ("cases",)])
def test_forget_everything_names_only_what_this_deployment_keeps(db: Path, kept: tuple[str, ...]) -> None:
    asked = memory.forget_all_ask(cases="cases" in kept)
    assert ("past cases" in asked) == ("cases" in kept)
    assert asked.endswith("Reply 'yes' to confirm.")
    if not kept:
        assert ask_as(ASHA, "forget everything", make_deps(db)).answer.text == asked == (
            "This deletes your saved terms, your default scope, your past questions and "
            "all your other threads. Reply 'yes' to confirm.")


# --- isolation, end to end ------------------------------------------------------------------

def test_another_users_thread_looks_exactly_like_a_made_up_one(db: Path) -> None:
    deps = make_deps(db)
    t = ask_as(ASHA, Q_CANADA, deps)
    theirs = ask_as(RAVI, "and France?", deps, thread=t.thread)
    made_up = ask_as(RAVI, "and France?", deps, thread="0" * 32)
    bad = ask_as(RAVI, "and France?", deps, thread="a#b")
    assert theirs.answer.text == made_up.answer.text == bad.answer.text == NO_THREAD
    assert theirs.status == made_up.status == "refused" and theirs.thread is None
    assert deps.store.get("u:asha", "thread", t.thread)["turns"] == 1    # untouched


def test_saved_terms_and_defaults_do_not_cross_users(db: Path) -> None:
    deps = make_deps(db)
    ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    ask_as(ASHA, "set my default to Canada", deps)
    r = ask_as(RAVI, "What were internet sales of MB38 in 2013?", deps)
    assert r.standalone == "What were internet sales of MB38 in 2013?" and r.memory_used == []
    assert r.status == "not_understood"
    r = ask_as(RAVI, "What were internet sales in 2013?", deps)
    assert r.standalone == "What were internet sales in 2013?" and r.rewrites == []
    assert r.answer.rows == rows_of("What were internet sales in 2013?", db)


def test_what_do_you_remember_and_forget_everything_are_per_user(db: Path) -> None:
    deps = make_deps(db)
    a = ask_as(ASHA, f"remember that MB38 means {BIKE}", deps)
    ask_as(ASHA, "set my default to Canada", deps, thread=a.thread)
    r = ask_as(RAVI, "what do you remember?", deps)
    assert "MB38" not in r.answer.text and "Canada" not in r.answer.text
    assert "Past threads: 0." in r.answer.text           # asha's thread is not counted
    b = ask_as(RAVI, "forget everything", deps)
    ask_as(RAVI, "yes", deps, thread=b.thread)
    assert deps.store.get("u:asha", "term", "mb38") is not None
    assert deps.store.get("u:asha", "pref", "default_scope") is not None
    assert deps.store.get("u:asha", "thread", a.thread) is not None


def test_limits_are_per_user(db: Path) -> None:
    sql = book_sql()
    deps = make_deps(db, sql=sql, limits=Limits(per_minute=2, calls_per_day=200, usd_per_day=1))
    for _ in range(2):
        assert ask_as(ASHA, Q_CANADA, deps).status == "answered"
    assert ask_as(ASHA, Q_CANADA, deps).status == "limited"
    assert ask_as(RAVI, Q_CANADA, deps).status == "answered"


# --- limits ---------------------------------------------------------------------------------

def test_the_21st_question_in_a_minute_is_limited_with_no_model_call(db: Path) -> None:
    sql = book_sql()
    deps = make_deps(db, sql=sql, limits=Limits())
    deps.limiter.clock = lambda: 1_000_020.0          # fixed inside one window
    for _ in range(20):
        assert ask_as(ASHA, Q_CANADA, deps).status == "answered"
    calls = len(sql.calls)
    t = ask_as(ASHA, Q_CANADA, deps)
    assert t.status == "limited" and len(sql.calls) == calls
    assert "20 questions in the last minute" in t.answer.text and "seconds" in t.answer.text
    assert chat.EXIT["limited"] == 5


def test_the_daily_call_cap(db: Path) -> None:
    sql = book_sql()
    deps = make_deps(db, sql=sql, limits=Limits(per_minute=100, calls_per_day=3, usd_per_day=1))
    for _ in range(3):
        assert ask_as(ASHA, Q_CANADA, deps).status == "answered"
    calls = len(sql.calls)
    t = ask_as(ASHA, Q_CANADA, deps)
    assert t.status == "limited" and len(sql.calls) == calls
    assert "today's limit of 3 questions" in t.answer.text and "00:00 UTC" in t.answer.text


def test_the_daily_dollar_cap(db: Path) -> None:
    sql = book_sql(usd=0.30)
    deps = make_deps(db, sql=sql, limits=Limits(per_minute=100, calls_per_day=100,
                                                usd_per_day=0.50))
    assert ask_as(ASHA, Q_CANADA, deps).status == "answered"      # $0.30 spent
    assert ask_as(ASHA, Q_CANADA, deps).status == "answered"      # $0.60: over after this
    calls = len(sql.calls)
    t = ask_as(ASHA, Q_CANADA, deps)
    assert t.status == "limited" and "spending limit of $0.50" in t.answer.text
    assert len(sql.calls) == calls
    assert ask_as(RAVI, Q_CANADA, deps).status == "answered"


def test_limits_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_RATE_PER_MIN", "5")
    monkeypatch.setenv("CHAT_DAILY_CALLS", "7")
    monkeypatch.setenv("CHAT_DAILY_USD", "0.25")
    assert Limits.from_env() == Limits(5, 7, 0.25)
    monkeypatch.delenv("CHAT_RATE_PER_MIN")
    assert Limits.from_env().per_minute == 20


# --- "you asked before" ---------------------------------------------------------------------

def test_you_asked_before_offers_only_your_own_questions(db: Path) -> None:
    deps = make_deps(db, embedder=FakeEmbedder())
    ask_as(ASHA, Q_CANADA, deps)
    miss = "What were internet sales in Atlas Laptop Canada in 2013?"
    r = ask_as(ASHA, miss, deps)
    assert r.status == "not_understood"
    assert {"label": f"You asked before: {Q_CANADA}", "rephrase": Q_CANADA} in r.answer.options
    r2 = ask_as(RAVI, miss, deps)
    assert not any(o["label"].startswith("You asked before") for o in r2.answer.options)
    # picking it is a follow-up option pick: the past question is asked again
    r3 = ask_as(ASHA, str(r.answer.options.index(
        {"label": f"You asked before: {Q_CANADA}", "rephrase": Q_CANADA}) + 1), deps,
        thread=r.thread)
    assert (r3.status, r3.standalone) == ("answered", Q_CANADA)


def test_no_embedder_no_history(db: Path) -> None:
    deps = make_deps(db)
    ask_as(ASHA, Q_CANADA, deps)
    assert deps.store.query("u:asha", "asked") == []


# --- the command line -----------------------------------------------------------------------

def test_cli_with_a_user_goes_through_the_session(db: Path, tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.core.providers.fake import question_key
    book = {question_key(q): (s, ["internet_sales"]) for q, s in BOOK.items()}
    monkeypatch.setattr(wiring, "golden_sql", lambda d: book)
    state = f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}"
    base = ["--db", str(db), "--docs", "off", "--forecast-store", "off", "--audit", "",
            "--state", state]
    assert chat.main([Q_CANADA, "--user", "asha", *base]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.startswith("thread ") and "turn 1 · user asha" in first
    thread = first.split()[1]
    assert chat.main(["and France?", "--user", "asha", "--thread", thread, *base]) == 0
    out = capsys.readouterr().out
    assert 'Read as: "What were internet sales in France in 2013?"' in out
    assert chat.main(["and France?", "--user", "ravi", "--thread", thread, *base]) == 3
    assert NO_THREAD in capsys.readouterr().out
    # the session commands read the same store
    assert session.main(["threads", "--user", "asha", "--state", state]) == 0
    assert thread in capsys.readouterr().out
    assert session.main(["show", thread, "--user", "asha", "--state", state]) == 0
    assert "read as: What were internet sales in France in 2013?" in capsys.readouterr().out
    assert session.main(["show", thread, "--user", "ravi", "--state", state]) == 1
    assert capsys.readouterr().out.strip() == NO_THREAD
    assert session.main(["forget", thread, "--user", "asha", "--state", state]) == 0
    assert capsys.readouterr().out.strip() == "Deleted."


def test_cli_without_a_user_is_stateless(db: Path, capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.core.providers.fake import question_key
    monkeypatch.delenv("REPORT_USER", raising=False)
    book = {question_key(q): (s, ["internet_sales"]) for q, s in BOOK.items()}
    monkeypatch.setattr(wiring, "golden_sql", lambda d: book)
    assert chat.main([Q_CANADA, "--db", str(db), "--docs", "off", "--forecast-store", "off",
                      "--audit", ""]) == 0
    assert not capsys.readouterr().out.startswith("thread ")


def test_store_is_only_touched_under_the_callers_owner(db: Path) -> None:
    class Spy(MemoryStore):
        owners: set[str] = set()

        def put(self, owner: str, *a: Any, **k: Any) -> bool:
            self.owners.add(owner)
            return super().put(owner, *a, **k)

        def get(self, owner: str, *a: Any, **k: Any) -> Any:
            self.owners.add(owner)
            return super().get(owner, *a, **k)

        def query(self, owner: str, *a: Any, **k: Any) -> Any:
            self.owners.add(owner)
            return super().query(owner, *a, **k)

    deps = make_deps(db, store=Spy(), embedder=FakeEmbedder())
    t = ask_as(RAVI, Q_CANADA, deps)
    for m in ("and France?", "what do you remember?", f"remember that MB38 means {BIKE}",
              "Sales of Atlas Laptop", "forget everything", "yes"):
        ask_as(RAVI, m, deps, thread=t.thread)
    assert Spy.owners == {"u:ravi"}


def test_what_do_you_remember_names_past_cases_only_for_a_person_who_has_one():
    store = MemoryStore()
    store.put("u:asha", "my_case", "case-1", {})
    assert "Past cases from your long investigations: 1." in remembered(store, "u:asha")
    assert "Past cases" not in remembered(store, "u:ravi")


def test_a_thread_is_deleted_90_days_after_its_last_use(tmp_path):
    now = [1_900_000_000.0]
    deps = make_deps(make_db(tmp_path), store=MemoryStore(clock=lambda: now[0]), clock=lambda: now[0])
    asha = User("asha")
    ask_as(asha, "remember that MB38 means Mountain-200 Black, 38", deps)
    first = ask_as(asha, Q_CANADA, deps)
    now[0] += 80 * 86400
    ask_as(asha, Q_CANADA, deps, thread=first.thread)                    # still in use
    now[0] += 80 * 86400                                                 # turn 1 is 160 days old
    assert get_thread(deps.store, "u:asha", first.thread)["turns"] == 2
    assert deps.store.get("u:asha", "turn", turn_key(first.thread, 1)) is None
    now[0] += 11 * 86400
    assert threads(deps.store, "u:asha") == []
    assert "MB38" in remembered(deps.store, "u:asha")                    # a saved term stays
