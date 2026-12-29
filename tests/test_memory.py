"""Saved terms (ADR-0022): parsed by regex, checked against the shared vocabulary, applied as
visible text, forgotten by a real delete. Memory is written only by an explicit message."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from session_helpers import make_db

from agentic_reporting.agents.sales_chat import memory
from agentic_reporting.agents.sales_chat.chat import knowledge
from agentic_reporting.agents.sales_chat.memory import Command, apply_terms, parse_command, save_term
from agentic_reporting.core.store.memory import MemoryStore

A = "u:asha"
AT = "2026-12-05T10:00:00+00:00"
BIKE = "Mountain-200 Black, 38"


@pytest.fixture
def kb(tmp_path: Path) -> tuple[Any, Any]:
    return knowledge(make_db(tmp_path))


@pytest.mark.parametrize("message, want", [
    ("remember that MTB means Mountain Bikes", Command("remember", "MTB", "Mountain Bikes")),
    ("remember: MTB = Mountain Bikes", Command("remember", "MTB", "Mountain Bikes")),
    ("Remember MTB=Mountain Bikes.", Command("remember", "MTB", "Mountain Bikes")),
    ("remember that 'MB38' is Mountain-200 Black, 38", Command("remember", "MB38", BIKE)),
    ("when I say margin I mean gross margin percent",
     Command("remember", "margin", "gross margin percent")),
    ("When I say margin, I mean gross margin percent.",
     Command("remember", "margin", "gross margin percent")),
    ("forget MTB", Command("forget", "MTB")),
    ("forget everything", Command("forget_all")),
    ("what do you remember?", Command("list")),
    ("What were internet sales in Canada in 2013?", None),
    ("Sales in Canada last month", None),
])
def test_commands_are_parsed_by_regex(message: str, want: Command | None) -> None:
    assert parse_command(message) == want


def test_a_new_word_for_one_value_is_saved_and_applied(kb: Any) -> None:
    s = MemoryStore()
    ok, text = save_term(s, A, Command("remember", "MB38", BIKE), kb, AT)
    assert ok and "MB38" in text
    assert s.get(A, "term", "mb38")["target"] == BIKE
    out, notes, used = apply_terms(s, A, "Internet sales of mb38 in 2013?", kb[0])
    assert out == f"Internet sales of {BIKE} in 2013?"
    assert notes == [f"Used your saved term: MB38 = {BIKE}"] and used == ["term:mb38"]
    # whole words only
    assert apply_terms(s, A, "Internet sales of MB380 in 2013?", kb[0])[0] == \
        "Internet sales of MB380 in 2013?"


def test_a_target_is_normalised_to_the_known_value(kb: Any) -> None:
    s = MemoryStore()
    assert save_term(s, A, Command("remember", "MB38", "mountain-200 black 38"), kb, AT)[0]
    assert s.get(A, "term", "mb38")["target"] == BIKE


@pytest.mark.parametrize("phrase, target, why", [
    ("sales", "internet sales", "already means"),          # a shared metric word
    ("Canada", "France", "already means"),                 # a shared value
    ("my bike", BIKE, "already means"),                    # one shared word inside
    ("region", "France", "already means"),                 # a column word
    ("forecast", "internet sales", "already means"),       # a word of the forecast route
    ("MB38", "Atlas Laptop", "not one known value"),       # target resolves to nothing
    ("MB38", "Canada France", "not one known value"),      # two values
    ("MB38", f"internet sales of {BIKE}", "not one known value"),   # a question, not a name
    ("the", BIKE, "only common words"),
    ("a b c d e", BIKE, "1 to 4 words"),
])
def test_refused_terms(kb: Any, phrase: str, target: str, why: str) -> None:
    s = MemoryStore()
    ok, text = save_term(s, A, Command("remember", phrase, target), kb, AT)
    assert not ok and why in text
    assert s.query(A, "term") == []


def test_a_shared_word_is_refused_with_the_reason(kb: Any) -> None:
    ok, text = save_term(MemoryStore(), A, Command("remember", "sales", "internet sales"), kb, AT)
    assert "two users' numbers disagree" in text


def test_settling_an_ambiguous_word(kb: Any) -> None:
    s = MemoryStore()
    ok, _ = save_term(s, A, Command("remember", "margin", "internet sales"), kb, AT)
    assert not ok                                    # not one of margin's two meanings
    ok, _ = save_term(s, A, Command("remember", "margin", "gross margin percent"), kb, AT)
    assert ok
    out, notes, _ = apply_terms(s, A, "What was the margin in Canada in 2013?", kb[0])
    assert out == "What was the gross margin percent in Canada in 2013?" and notes
    # "gross margin" already has one meaning: the term must not touch it
    q = "What was the gross margin in Canada in 2013?"
    assert apply_terms(s, A, q, kb[0]) == (q, [], [])


def test_longest_phrase_first(kb: Any) -> None:
    s = MemoryStore()
    assert save_term(s, A, Command("remember", "MB", "Road-150 Red, 44"), kb, AT)[0]
    assert save_term(s, A, Command("remember", "MB zq", BIKE), kb, AT)[0]
    assert apply_terms(s, A, "Internet sales of MB zq in 2013", kb[0])[0] == \
        f"Internet sales of {BIKE} in 2013"


def test_the_term_cap(kb: Any) -> None:
    s = MemoryStore()
    for i in range(memory.MAX_TERMS):
        s.put(A, "term", f"zz{i}", {"phrase": f"zz{i}", "target": BIKE})
    ok, text = save_term(s, A, Command("remember", "MB38", BIKE), kb, AT)
    assert not ok and "100" in text


def test_forget_is_a_real_delete(kb: Any) -> None:
    s = MemoryStore()
    save_term(s, A, Command("remember", "MB38", BIKE), kb, AT)
    assert memory.forget_term(s, A, "mb38") == "Forgotten: 'mb38'."
    assert s.get(A, "term", "mb38") is None
    assert "no saved term" in memory.forget_term(s, A, "mb38")


def test_terms_are_per_owner(kb: Any) -> None:
    s = MemoryStore()
    save_term(s, A, Command("remember", "MB38", BIKE), kb, AT)
    q = "Internet sales of MB38 in 2013?"
    assert apply_terms(s, "u:ravi", q, kb[0]) == (q, [], [])
