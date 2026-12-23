"""The shared daily limit of the signed-in chat (design audit, 23 Dec 2026): anybody with a Google
account can sign in, so a limit per person alone is no limit on the bill."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from session_helpers import Q_CANADA, book_sql, make_db, make_deps

from agentic_reporting.chat_limits import Limits, check_limits
from agentic_reporting.identity import User
from agentic_reporting.session import ask_as
from agentic_reporting.store.base import ORG


def deps_with(tmp_path, usd=0.0, **limits):
    return make_deps(make_db(tmp_path), sql=book_sql(usd), limits=Limits(50, 3, 0.5, **limits))


def status(deps, name):
    return ask_as(User(name), Q_CANADA, deps).status


def test_new_accounts_do_not_add_to_the_bill(tmp_path):
    deps = deps_with(tmp_path, team_calls_per_day=2)
    assert [status(deps, f"user{i}") for i in range(4)] == ["answered", "answered", "limited", "limited"]
    text = ask_as(User("late"), Q_CANADA, deps).answer.text
    assert "all signed-in users" in text and "00:00 UTC" in text


def test_dollars_spent_by_everybody_count_together(tmp_path):
    deps = deps_with(tmp_path, usd=0.3, team_usd_per_day=0.5)
    assert [status(deps, name) for name in ("a", "b", "c")] == ["answered", "answered", "limited"]


def test_somebody_past_their_own_limit_cannot_use_up_the_shared_one(tmp_path):
    deps = deps_with(tmp_path, team_calls_per_day=5)
    seen = [status(deps, "greedy") for _ in range(10)]
    assert seen.count("answered") == 3
    assert status(deps, "other") == "answered"


def test_questions_at_the_same_moment_cannot_pass_the_shared_limit(tmp_path):
    deps = deps_with(tmp_path, team_calls_per_day=5)
    with ThreadPoolExecutor(max_workers=8) as pool:
        refused = list(pool.map(lambda i: check_limits(f"u:p{i}", deps, deps.clock()), range(20)))
    assert refused.count(None) == 5


def test_without_the_setting_nothing_shared_is_counted(tmp_path, monkeypatch):
    for name in ("CHAT_TEAM_DAILY_CALLS", "CHAT_TEAM_DAILY_USD"):
        monkeypatch.delenv(name, raising=False)
    deps = deps_with(tmp_path)
    assert Limits.from_env().team() == {} and status(deps, "a") == "answered"
    assert deps.store.query(ORG, "budget") == []


def test_the_cloud_settings_are_read(monkeypatch):
    monkeypatch.setenv("CHAT_TEAM_DAILY_CALLS", "500")
    monkeypatch.setenv("CHAT_TEAM_DAILY_USD", "1")
    assert Limits.from_env().team() == {"calls": 500, "usd": pytest.approx(1.0)}
