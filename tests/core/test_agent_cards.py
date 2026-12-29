"""The Agents page: every agent has a card; numbers only for the agents whose runs are measured."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_reporting.core import agent_cards, ops
from agentic_reporting.core.agent_manifest import all_manifests
from agentic_reporting.core.store import store_from_env


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    agent_cards._CARDS.forget()
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}")
    monkeypatch.setenv("AR_RELEASE", "release-abc1234")


def test_every_agent_has_a_card_with_the_prompts_of_the_release() -> None:
    page = agent_cards.cards()
    assert page.release == "release-abc1234"
    assert [card.manifest for card in page.agents] == all_manifests()
    assert all(set(card.prompt_hashes) == set(card.manifest.prompts) for card in page.agents)
    assert all(set(card.skill_hashes) == set(card.manifest.skills) for card in page.agents)
    assert any(card.skill_hashes for card in page.agents)


def test_numbers_are_the_agents_own_rows_and_an_unmeasured_agent_has_none() -> None:
    store = store_from_env()
    ops.record(store, {"route": "sql", "cost_usd": 0.002}, seconds=2.0)
    ops.record(store, {"route": "documents", "cost_usd": 0.001, "error": True}, seconds=4.0)
    ops.record(store, {"route": "investigate", "cost_usd": 0.03}, seconds=30.0)
    ops.record(store, {"route": "case_investigate", "cost_usd": 0.01}, seconds=20.0)
    ops.record(store, {"route": "case_review", "cost_usd": 0.0004}, seconds=25.0)
    numbers = {card.manifest.name: card.numbers for card in agent_cards.cards().agents}
    chat, investigation = numbers["sales_chat"], numbers["investigation"]
    assert chat is not None and investigation is not None
    assert (chat.runs, chat.errors, chat.p50_seconds, chat.cost_usd) == (2, 1, 2.0, 0.003)
    assert (investigation.runs, investigation.p50_seconds) == (2, 20.0)
    assert numbers["demand_agent"].cost_usd == 0.0004
    assert numbers["report"] is None and numbers["improvement"] is None


def test_a_day_without_questions_is_nought_runs_and_no_time() -> None:
    chat = next(card.numbers for card in agent_cards.cards().agents if card.manifest.name == "sales_chat")
    assert chat is not None and (chat.runs, chat.p50_seconds) == (0, None)


def test_the_page_says_which_model_calls_carry_no_stamp() -> None:
    said = " ".join(agent_cards.cards().calls_without_stamp)
    assert "pictures" in said and "Screening" in said


def test_the_page_is_built_once_a_minute_at_most(monkeypatch: pytest.MonkeyPatch) -> None:
    first = agent_cards.cards()
    ops.record(store_from_env(), {"route": "sql"}, seconds=1.0)
    assert agent_cards.cards() is first
