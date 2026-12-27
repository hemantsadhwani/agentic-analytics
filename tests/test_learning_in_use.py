"""Learned names while people ask: who gets them, who wins, what is saved, and "off" (ADR-0046)."""

from __future__ import annotations

import hashlib
import json

import pytest
from learning_helpers import (
    ASK,
    GERMANS,
    KNOWN,
    MONTH,
    UMSATZ,
    ask_and_explain,
    learn_umsatz,
    small_stage,
)
from session_helpers import AW, needs_aw

from agentic_reporting import answer_cache, chat, session
from agentic_reporting.day_budget import MemoryBudget
from agentic_reporting.demo_api import Demo, DemoSetup
from agentic_reporting.identity import User
from agentic_reporting.learning import evidence, learner, steps
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.targets import vocabulary_of
from eval.learning_crowd import CodeSQL, ask_public, say

pytestmark = needs_aw
SALES, MARGIN = "metric:total_sales", "metric:total_gross_margin"
HELMETS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Helmets"
CAPS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Caps"


@pytest.fixture(scope="module")
def learned(tmp_path_factory):
    """Everybody who asks about Germany has "umsatz" now. Tests here only read."""
    stage = small_stage(tmp_path_factory.mktemp("learned"))
    learn_umsatz(stage)
    return stage


def release(stage, *names: LearnedName) -> None:
    """Put names live without a run."""
    live = stage.library.pointer().version
    stage.library.release(NamesVersion(version=0, run=f"test-{live}", day="2027-01-01", based_on=live,
                                       why="a test", names=names))


def name(word: str, target: str, country: str | None, **more) -> LearnedName:
    fields = {"typed": word, "stage": "country" if country else "everywhere", "people": 6,
              "since": "2027-01-01"} | more
    return LearnedName(word=word, target=target, country=country, **fields)


def events(stage) -> list[tuple]:
    return sorted((s.event, s.word, s.meaning, s.country) for s in stage.learner.signals.read_all())


# --- from the first question to everybody ------------------------------------------------------------

def test_the_word_answers_like_the_known_words(learned):
    taught, known = ask_public(learned, ASK), ask_public(learned, KNOWN)
    assert (taught.status, taught.rows) == ("answered", known.rows)
    assert "a name learned from how 8 people in Germany used it" in taught.assumptions[0]
    assert taught.understood[0]["source"] == "learned name"
    assert taught.versions["learned_names"] == learned.library.live().version
    assert taught.versions["ontology"].startswith("entities ")
    assert known.learned is None and known.versions == taught.versions


def test_another_country_does_not_get_it(learned):
    assert ask_public(learned, "What was umsatz in France in 2013?").status == "not_understood"
    # no country in the question, and only one country knows the word: ask, do not guess
    asked = ask_public(learned, "What was umsatz in 2013?")
    assert asked.status == "clarify"
    assert asked.options[0]["rephrase"] == "What was total sales in 2013?"


def test_a_trial_reaches_a_share_of_signed_in_people_and_no_visitor(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, name("umsatz", SALES, "Germany", stage="trial", percent=25))
    codes = [f"p{number}" for number in range(40)]
    seen = [code for code in codes if say(stage, code, UMSATZ, ASK).answer.learned]
    assert 3 <= len(seen) <= 18
    assert ask_public(stage, ASK).status == "not_understood"


def test_a_word_typed_as_one_is_not_found_in_two_ordinary_words(tmp_path):
    stage = small_stage(tmp_path)
    ordinary = ("How many black products did we sell in 2012?", "What did we sell in Germany in 2013?")
    before = [ask_public(stage, question) for question in ordinary]
    release(stage, name("sell in", "metric:reseller_sales", "Germany", typed="sell-in"))
    assert ask_public(stage, "What was sell-in in Germany in 2013?").learned
    after = [ask_public(stage, question) for question in ordinary]
    assert [(a.status, a.rows, a.learned) for a in after] == [(b.status, b.rows, None) for b in before]


def test_two_countries_with_two_meanings(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, name("lid", HELMETS, "Australia", typed="lids"), name("lid", CAPS, "Canada", typed="lids"))
    frame = "What were total sales of {} in {} in 2013?"
    assert ask_public(stage, frame.format("lids", "Australia")).rows == \
        ask_public(stage, frame.format("Helmets", "Australia")).rows
    assert ask_public(stage, frame.format("lids", "Canada")).rows == \
        ask_public(stage, frame.format("Caps", "Canada")).rows
    both = ask_public(stage, "What were total sales of lids in Australia and Canada in 2013?")
    assert (both.status, len(both.options)) == ("clarify", 2)


# --- who wins ----------------------------------------------------------------------------------------

def test_the_shared_vocabulary_wins_over_a_learned_name(tmp_path):
    stage = small_stage(tmp_path)
    before = ask_public(stage, "What was turnover in Germany in 2013?")
    release(stage, name("turnover", MARGIN, "Germany"), name("bike", HELMETS, "Germany"))
    after = ask_public(stage, "What was turnover in Germany in 2013?")
    assert (after.rows, after.learned) == (before.rows, None)
    assert ask_public(stage, "What were total sales of bikes in Germany in 2013?").learned is None


def test_a_persons_own_word_wins_over_everybodys(learned):
    say(learned, "own", UMSATZ, "remember that umsatz means total gross margin")
    mine = say(learned, "own", UMSATZ, ASK)
    assert mine.answer.learned is None
    assert mine.answer.rows == ask_public(learned, "What was total gross margin in Germany in 2013?").rows


# --- what a turn teaches -----------------------------------------------------------------------------

def test_the_next_question_says_what_the_word_meant(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS[:1])
    assert events(stage) == [("meant", "umsatz", SALES, "Germany"), ("unknown", "umsatz", None, "Germany")]
    stored = json.dumps([body for _, body in stage.learner.signals._items(None)])
    assert GERMANS[0] not in stored and "2013" not in stored        # no person, not the question


@pytest.mark.parametrize("then", [
    "What were total sales in Germany in 2012?",                    # another year
    "What were total sales in France in 2013?",                     # another place
    "What were total sales of Helmets in Germany in 2013?",         # one thing more
])
def test_a_different_question_says_nothing_about_the_word(then):
    assert evidence.what_was_meant(ASK, ["umsatz"], then, vocabulary_of(AW)) is None


def test_visitors_are_one_person_who_teaches_no_meaning(tmp_path):
    stage = small_stage(tmp_path)
    for _ in range(12):
        ask_public(stage, ASK)
        ask_public(stage, KNOWN)
    assert events(stage) == [("unknown", "umsatz", None, "Germany")]


def test_an_objection_is_saved_and_takes_the_word_back(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    for person in GERMANS[:3]:
        say(stage, person, UMSATZ, ASK)
        say(stage, person, UMSATZ, "No, I meant total gross margin in Germany in 2013")
    assert ("corrected", "umsatz", MARGIN, "Germany") in events(stage)
    state = steps.run_all(stage.job, "after-the-objections")
    assert state["released"] and stage.library.live().names == ()
    assert ask_public(stage, ASK).status == "not_understood"
    stage.now[0] += MONTH
    ask_and_explain(stage, GERMANS)
    assert steps.run_all(stage.job, "next")["released"] is False     # it does not come back by itself


def test_forget_everything_takes_the_persons_records_too(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS[:2])
    say(stage, GERMANS[0], UMSATZ, "forget everything")
    say(stage, GERMANS[0], UMSATZ, "yes")
    left = {signal.person for signal in stage.learner.signals.read_all()}
    assert left == {stage.learner._code(GERMANS[1])}


def test_a_store_that_fails_never_costs_an_answer(tmp_path, monkeypatch):
    stage = small_stage(tmp_path)

    def broken(*args, **kwargs):
        raise ConnectionError("away")
    monkeypatch.setattr(stage.learner.signals, "save", broken)
    assert ask_public(stage, ASK).status == "not_understood"
    assert session.ask_as(User("g1"), ASK, stage.deps).answer.status == "not_understood"


# --- the audit row and the cache ---------------------------------------------------------------------

def test_the_audit_row_has_both_versions_and_the_chain_holds(learned, tmp_path):
    path = tmp_path / "audit.jsonl"
    names = learned.learner.names_for(None)
    for options in (chat.AskOptions(audit=path), chat.AskOptions(audit=path, learned=names),
                    chat.AskOptions(audit=path, learned=names)):
        chat.ask(ASK, AW, CodeSQL(), options=options)
    lines = path.read_text("utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert "versions" not in rows[0]
    assert rows[1]["versions"] == dict(names.versions) and rows[1]["learned"] == {"umsatz": SALES}
    for before, row in zip(lines, rows[1:], strict=False):
        assert row["prev"] == hashlib.sha256(before.encode()).hexdigest()


def test_a_new_version_never_gets_an_old_answer(tmp_path):
    stage = small_stage(tmp_path)

    def key(options):
        return answer_cache.key_for(KNOWN, AW, options)
    off, empty = key(chat.AskOptions()), key(chat.AskOptions(learned=stage.learner.names_for(None)))
    release(stage, name("umsatz", SALES, "Germany"))
    after = key(chat.AskOptions(learned=stage.learner.names_for(None)))
    assert len({off, empty, after}) == 3


# --- off ---------------------------------------------------------------------------------------------

QUESTIONS = (ASK, KNOWN, "What was turnover in France in 2013?", "Which one is best?", "hello")


def test_off_nothing_changes_and_no_store_is_opened(monkeypatch):
    monkeypatch.delenv("LEARNING_ENABLED", raising=False)

    def opened():
        raise AssertionError("the store was opened with the feature off")
    assert learner.learner_from_env(AW, opened) is None
    for question in QUESTIONS:
        answer = chat.ask(question, AW, CodeSQL())
        assert answer.versions is None and answer.learned is None
        assert not {"versions", "learned", "unknown"} & set(answer.to_dict())


def test_on_with_nothing_learned_answers_the_same(tmp_path):
    stage = small_stage(tmp_path)
    for question in QUESTIONS:
        off = chat.ask(question, AW, CodeSQL()).to_dict()
        on = ask_public(stage, question).to_dict()
        assert on.pop("versions")["learned_names"] == 0
        assert on | {"latency_ms": 0} == off | {"latency_ms": 0}


def test_the_switch_is_one_setting(monkeypatch, tmp_path):
    setup = DemoSetup(AW, "fake", "fake", MemoryBudget(10, 1.0), True)
    monkeypatch.setenv("LEARNING_STORE", (tmp_path / "learning").as_uri())
    monkeypatch.setenv("LEARNING_PERSON_KEY", "a test key")
    monkeypatch.setenv("LEARNING_ENABLED", "0")
    assert Demo(setup).learner is None
    monkeypatch.setenv("LEARNING_ENABLED", "1")
    assert Demo(setup).learner is not None
