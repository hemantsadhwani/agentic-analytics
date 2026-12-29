"""The answer cache (``answer_cache.py``), offline: a fake Redis server, the real chat and session."""

from __future__ import annotations

import shutil

import pytest
from session_helpers import Q_CANADA, book_sql, make_db, make_deps

from agentic_reporting.agents.sales_chat import answer_cache, chat
from agentic_reporting.agents.sales_chat.session import ask_as
from agentic_reporting.core.identity import User
from agentic_reporting.core.providers.fake import FactsFakeProvider

fakeredis = pytest.importorskip("fakeredis")


@pytest.fixture
def server(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setenv("ANSWER_CACHE", "redis://cache.test")
    monkeypatch.setattr(answer_cache, "_client", lambda url: client)
    return client


@pytest.fixture
def db(tmp_path):
    return shutil.copy(make_db(tmp_path), tmp_path / "copy.sqlite")


class Counting:
    """The fake SQL writer; ``calls`` counts the model calls."""

    def __init__(self) -> None:
        self.inner, self.calls = book_sql(0.01), 0
        self.name, self.model = self.inner.name, self.inner.model

    def complete(self, **kw):
        self.calls += 1
        return self.inner.complete(**kw)


def ask(question, db, sql, **options):
    return answer_cache.ask(question, db, sql, FactsFakeProvider(), options=chat.AskOptions(**options))


def test_the_second_time_costs_nothing_and_says_the_same(server, db):
    sql = Counting()
    first, again = ask(Q_CANADA, db, sql), ask("  " + Q_CANADA.upper(), db, sql)
    assert sql.calls == 1 and (first.text, first.rows) == (again.text, again.rows)
    assert first.cost_usd > 0 and again.cost_usd == 0
    assert 0 < server.ttl(server.keys()[0]) <= answer_cache.KEEP_SECONDS


def test_off_by_default(db, monkeypatch):
    monkeypatch.delenv("ANSWER_CACHE", raising=False)
    monkeypatch.setattr(answer_cache, "_client", lambda url: pytest.fail("no cache is set"))
    sql = Counting()
    assert [ask(Q_CANADA, db, sql).status for _ in range(2)] == ["answered"] * 2 and sql.calls == 2


def test_new_data_never_returns_an_old_answer(server, db):
    import sqlite3
    ask(Q_CANADA, db, Counting())
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM FactInternetSales")
    conn.close()
    sql = Counting()
    new = ask(Q_CANADA, db, sql)
    assert sql.calls == 1 and new.rows == [[None]] and len(server.keys()) == 2


def test_another_model_or_metric_is_another_question(server, db, monkeypatch):
    options = chat.AskOptions()
    key = answer_cache.key_for(Q_CANADA, db, options)
    assert key != answer_cache.key_for(Q_CANADA.replace("2013", "2012"), db, options)
    assert key != answer_cache.key_for(Q_CANADA, db, chat.AskOptions(metric="internet_sales"))
    monkeypatch.setenv("LLM_MODEL", "another")
    assert key != answer_cache.key_for(Q_CANADA, db, options)


@pytest.mark.parametrize("answer", [
    chat.ChatAnswer("refused", "q", "t", route="sql"), chat.ChatAnswer("clarify", "q", "t", route="sql"),
    chat.ChatAnswer("answered", "q", "t", route="documents"),
    chat.ChatAnswer("answered", "q", "t", route="forecast"),
    chat.ChatAnswer("answered", "q", "t", route="graph"),
    chat.ChatAnswer("answered", "q", "t", route="investigate"),
    chat.ChatAnswer("answered", "q", "t", route="memory"),
    chat.ChatAnswer("answered", "q", "t", route="sql", check={"ok": False})])
def test_what_is_never_kept(answer):
    assert not answer_cache.may_keep(answer)


def test_what_one_person_saved_never_reaches_the_cache(server, db):
    """Two people with the same word for different things; the cache holds neither answer."""
    deps = make_deps(db, sql=book_sql())
    for name, place in (("asha", "Canada"), ("ravi", "France")):
        ask_as(User(name), f"remember that MYPLACE means {place}", deps)
        got = ask_as(User(name), "What were internet sales in MYPLACE in 2013?", deps)
        assert got.answer.status == "answered" and place in got.standalone
    first = ask_as(User("asha"), Q_CANADA, deps)                     # kept: asked as it stands
    ask_as(User("asha"), "and France?", deps, thread=first.thread)   # a follow-up: not kept
    assert len(server.keys()) == 1


def test_a_broken_cache_changes_no_answer(db, monkeypatch, capsys):
    class Down:
        def get(self, *a):
            raise OSError("down")
        set = get
    monkeypatch.setenv("ANSWER_CACHE", "redis://cache.test")
    monkeypatch.setattr(answer_cache, "_client", lambda url: Down())
    assert ask(Q_CANADA, db, Counting()).status == "answered"
    assert capsys.readouterr().out.count("answer_cache_failed") == 2


def test_an_answer_from_the_cache_is_audited(server, db, tmp_path):
    import json
    log = tmp_path / "audit.jsonl"
    for _ in range(2):
        ask(Q_CANADA, db, Counting(), audit=log)
    lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert [x.get("cached") for x in lines] == [None, True]
