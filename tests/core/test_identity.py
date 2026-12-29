"""The ``User`` record, owner names, and the command-line identity (ADR-0019)."""

from __future__ import annotations

import pytest

from agentic_reporting.core import identity
from agentic_reporting.core.identity import ORG, ROLES, User, local_user, owner_of, valid_user_id
from agentic_reporting.core.store.base import valid_owner


@pytest.fixture(autouse=True)
def _no_identity_env(monkeypatch):
    monkeypatch.delenv("REPORT_USER", raising=False)
    monkeypatch.delenv("REPORT_ROLES", raising=False)


@pytest.mark.parametrize("uid", ["a", "asha", "Asha.K", "asha@example.com", "a+b", "x-1_2",
                                 "7", "a" * 128, "0b1e2c3d-sub-id"])
def test_good_user_ids(uid):
    assert valid_user_id(uid)
    assert User(uid).user_id == uid


@pytest.mark.parametrize("uid", ["", " ", "a b", "a:b", "a/b", "a#b", ".a", "-a", "@a",
                                 "a" * 129, "a\n", "naïve", None, 3])
def test_bad_user_ids(uid):
    assert not valid_user_id(uid)
    with pytest.raises(ValueError, match="bad user id"):
        User(uid)


def test_roles():
    assert {"approver"} == ROLES
    u = User("asha", roles=["approver"])           # a list is accepted, stored as a frozenset
    assert u.roles == frozenset({"approver"}) and u.has_role("approver")
    assert not User("ravi").has_role("approver")
    with pytest.raises(ValueError, match="unknown role"):
        User("asha", roles=frozenset({"admin"}))


def test_user_is_frozen():
    u = User("asha")
    with pytest.raises(AttributeError):
        u.user_id = "ravi"                             # type: ignore[misc]


def test_owner_of_cannot_be_org_or_forged():
    assert owner_of(User("asha")) == "u:asha"
    assert owner_of(User("org")) == "u:org" != ORG     # a user called "org" is not the org
    assert valid_owner(owner_of(User("asha@example.com")))
    assert valid_owner(ORG)
    assert not valid_owner("u:asha:extra")             # ':' cannot appear in a user id


def test_local_user_order(monkeypatch):
    monkeypatch.setattr(identity.getpass, "getuser", lambda: "Hemant S")
    assert local_user() == User("hemant-s")                       # OS login, cleaned
    monkeypatch.setenv("REPORT_USER", "ravi")
    monkeypatch.setenv("REPORT_ROLES", "approver")
    assert local_user() == User("ravi", roles=frozenset({"approver"}))   # environment
    assert local_user("asha", "") == User("asha")                  # arguments win
    assert local_user("asha", " approver , ") == User("asha", roles=frozenset({"approver"}))


def test_local_user_refuses_bad_claims(monkeypatch):
    monkeypatch.setenv("REPORT_USER", "a:b")
    with pytest.raises(ValueError):
        local_user()
    with pytest.raises(ValueError, match="unknown role"):
        local_user("asha", "approver,admin")


@pytest.mark.parametrize("login,expected", [("DOMAIN\\Asha", "domain-asha"), ("..x", "x"),
                                            ("", "local"), ("___", "local"), ("José", "jos-")])
def test_os_login_is_cleaned(monkeypatch, login, expected):
    monkeypatch.setattr(identity.getpass, "getuser", lambda: login)
    assert local_user().user_id == expected


def test_no_login_name(monkeypatch):
    def boom():
        raise OSError("no login")
    monkeypatch.setattr(identity.getpass, "getuser", boom)
    assert local_user().user_id == "local"
