"""The default scope (ADR-0022): one value per column, added as visible text, re-checked."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from session_helpers import make_db

from agentic_reporting.agents.sales_chat import preferences
from agentic_reporting.agents.sales_chat.chat import knowledge
from agentic_reporting.agents.sales_chat.preferences import (
    DefaultChoice,
    apply_default,
    parse_command,
    scope,
    set_default,
)
from agentic_reporting.core.store.memory import MemoryStore

A = "u:asha"
AT = "2026-12-05T10:00:00+00:00"
REGION = "DimSalesTerritory.SalesTerritoryRegion"


@pytest.fixture
def kb(tmp_path: Path) -> tuple[Any, Any]:
    return knowledge(make_db(tmp_path))


@pytest.mark.parametrize("message, want", [
    ("set my default territory to Canada", ("set", "territory", "Canada")),
    ("my default is Canada", ("set", "", "Canada")),
    ("Set my default to 'Canada'.", ("set", "", "Canada")),
    ("clear my default", ("clear", "", "")),
    ("clear my default territory", ("clear", "territory", "")),
    ("What were internet sales in Canada in 2013?", None),
])
def test_commands(message: str, want: tuple | None) -> None:
    assert parse_command(message) == want


def test_set_apply_and_clear(kb: Any) -> None:
    g, idx = kb
    s = MemoryStore()
    ok, text = set_default(s, A, DefaultChoice("territory", "canada"), idx, AT)
    assert ok and "Canada" in text
    sc = scope(s, A)
    assert sc == {REGION: {"value": "Canada", "label": "sales territory region"}}
    q, notes, used = apply_default("What were internet sales in 2013?", sc, g, idx)
    assert q == "What were internet sales in 2013, for Canada?"
    assert notes == ["Used your default scope: Sales territory region = Canada (say 'clear my "
                     "default' to remove it)"] and used == ["pref:default_scope"]
    # a question that names a region itself is not touched
    q = "What were internet sales in France in 2013?"
    assert apply_default(q, sc, g, idx) == (q, [], [])
    # one value per column: a new one replaces the old
    set_default(s, A, DefaultChoice("", "France"), idx, AT)
    assert scope(s, A)[REGION]["value"] == "France"
    assert preferences.clear_default(s, A, "", AT).startswith("Cleared")
    assert s.get(A, "pref", "default_scope") is None
    assert preferences.clear_default(s, A, "", AT) == "You have no default scope."


@pytest.mark.parametrize("what, value, why", [
    ("", "Atlas Laptop", "not exactly one known value"),
    ("", "Canada France", "not exactly one known value"),
    ("product", "Canada", "not a product"),
])
def test_refused(kb: Any, what: str, value: str, why: str) -> None:
    s = MemoryStore()
    ok, text = set_default(s, A, DefaultChoice(what, value), kb[1], AT)
    assert not ok and why in text and scope(s, A) == {}


def test_a_default_that_does_not_read_back_is_not_added(kb: Any, monkeypatch: Any) -> None:
    g, idx = kb
    sc = {REGION: {"value": "Canada", "label": "sales territory region"}}
    monkeypatch.setattr(preferences, "add_before_end", lambda text, add: text + ", for France")
    q = "What were internet sales in 2013?"
    out, notes, used = apply_default(q, sc, g, idx)
    assert out == q and used == [] and notes[0].startswith("Did not add your default scope")


def test_a_question_without_a_question_mark(kb: Any) -> None:
    g, idx = kb
    sc = {REGION: {"value": "Canada", "label": "sales territory region"}}
    assert apply_default("Internet sales in 2013", sc, g, idx)[0] == \
        "Internet sales in 2013, for Canada"
