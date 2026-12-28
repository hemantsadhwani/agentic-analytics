"""What the second look at the learning loop found, each as a test that failed first (ADR-0046).

The numbers N2 to N12 are that review's own (28 Dec 2026). N1 and N3 are about the evaluation:
``test_learning_proof.py``.
"""

from __future__ import annotations

import itertools
import json
from collections import Counter

import pytest
from learning_helpers import (
    ASK,
    GERMANS,
    KNOWN,
    UMSATZ,
    ask_and_explain,
    learn_umsatz,
    release,
    run_with_yes,
    small_stage,
)
from session_helpers import needs_aw

from agentic_reporting.learning import steps, testing
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.signals import KIND
from agentic_reporting.providers.base import ProviderUnavailable
from agentic_reporting.store.base import ORG
from eval.learning_crowd import CodeSQL, ScriptedDrafter, ask_public, say

pytestmark = needs_aw
SALES = "metric:total_sales"
DAY = "2027-05-01"
KNOWN_FORM = "What was total sales in Germany in 2013?"


def live(stage) -> list[tuple]:
    return sorted(((n.typed, n.country, n.stage) for n in stage.library.live().names), key=repr)


def stored(stage, event: str) -> list[tuple]:
    records = [body for _, body in stage.deps.store.query(ORG, KIND, limit=200)]
    return [(r["typed"], r["meaning"]) for r in records if r["event"] == event]


def german(word: str) -> str:
    return f"What was {word} in Germany in 2013?"


def name(country: str | None, stage: str = "country") -> LearnedName:
    return LearnedName(word="umsatz", typed="umsatz", target=SALES, country=country, stage=stage, people=8,
                       since="2027-01-01", item="umsatz")


def known_everywhere(stage) -> None:
    release(stage, name("Germany"), name("France"), name(None, "everywhere"))


# --- N2. a model that is away says nothing about a word ---------------------------------------------------

class Away(CodeSQL):
    """The chat's model is away for some of its calls."""

    def __init__(self, calls=range(1, 1000)) -> None:
        self.asked, self.away = 0, calls

    def complete(self, **call):
        self.asked += 1
        if self.asked in self.away:
            raise ProviderUnavailable("throttled")
        return super().complete(**call)


def test_a_word_waits_when_the_model_is_away_and_nobody_is_told_it_failed(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    stage.job.asker = Away()
    assert run_with_yes(stage, "january")["released"] is False
    report = json.loads(stage.job.blobs.get("runs/january/report.json"))
    assert (report["not_tested"], report["refused"]) == (["umsatz.germany"], {})
    assert stage.job.blobs.keys("owner/") == stage.job.blobs.keys("judged/") == []
    stage.job.asker = CodeSQL()
    run_with_yes(stage, "february")
    assert live(stage) == [("umsatz", "Germany", "trial")]


@pytest.mark.parametrize("calls", [(2,), (2, 4), (1, 4)])
def test_a_half_that_was_not_answered_is_no_difference(tmp_path, calls):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    stage.job.asker = Away(calls)
    run_with_yes(stage, "january")
    assert live(stage) == [("umsatz", "Germany", "trial")]


def test_a_word_is_refused_only_after_two_real_differences(tmp_path, monkeypatch):
    stage, asked = small_stage(tmp_path), []
    ask_and_explain(stage, GERMANS)
    nothing, one, two = ["answered", []], ["answered", [[1]]], ["answered", [[2]]]
    replies = iter([nothing, two, one, two, one, one])      # known, with the word; known, with the word; ...

    def scripted(question, *args):
        asked.append(question)
        return next(replies, one), 0.0
    monkeypatch.setattr(testing.paid, "ask_for_rows", scripted)
    stage.job.asker = object()
    run_with_yes(stage, "january")
    assert asked[0::2][:3] == [KNOWN_FORM] * 3 and live(stage) == [("umsatz", "Germany", "trial")]


# --- N4. a no for one country reaches a word that holds everywhere ----------------------------------------

@pytest.mark.parametrize("country", ["Germany", "Canada"])       # with a name of its own there, and without
@pytest.mark.parametrize("command", ["refuse", "take_back"])
def test_a_no_for_one_country_ends_the_everywhere_name(tmp_path, command, country):
    stage = small_stage(tmp_path)
    known_everywhere(stage)
    if command == "refuse":
        stage.library.refuse("umsatz", country, day=DAY, why="not here")
    else:
        stage.library.take_back("umsatz", country, by="owner", day=DAY, why="not here")
    assert ("umsatz", None, "everywhere") not in live(stage)
    assert ("umsatz", "France", "country") in live(stage)
    assert ask_public(stage, f"What was umsatz in {country} in 2013?").learned is None
    assert ask_public(stage, "What was umsatz in France in 2013?").learned
    for person in GERMANS:
        ask_and_explain(stage, [person], f"What was umsatz in {country} in 2013?",
                        f"What were total sales in {country} in 2013?")
    run_with_yes(stage, "later")
    assert ask_public(stage, f"What was umsatz in {country} in 2013?").learned is None


def test_a_country_whose_people_object_ends_the_everywhere_name(tmp_path):
    stage = small_stage(tmp_path)
    known_everywhere(stage)
    for person in GERMANS[:3]:
        say(stage, person, UMSATZ, ASK)
        say(stage, person, UMSATZ, "No, I meant total gross margin in Germany in 2013")
    run_with_yes(stage, "later")
    assert live(stage) == [("umsatz", "France", "country")]


# --- N5. a refused word does not return with an old version ------------------------------------------------

def test_a_roll_back_never_brings_a_refused_word_back(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    was = stage.library.pointer().version
    other = LearnedName(word="dosh", typed="dosh", target=SALES, country="Australia", stage="country",
                        people=8, since="2027-01-01", item="dosh")
    release(stage, *stage.library.live().names, other)
    both = stage.library.pointer().version
    stage.library.refuse("umsatz", "Germany", day=DAY, why="no")
    assert stage.library.roll_back(was, by="owner", day=DAY, why="undo") == stage.library.live().version
    assert live(stage) == []
    stage.library.roll_back(both, by="owner", day=DAY, why="undo")
    assert live(stage) == [("dosh", "Australia", "country")]


def test_a_word_refused_during_a_run_is_not_released_by_it(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    for step in ("group", "propose", "route", "test"):
        steps.run_step(stage.job, step, "january")
    stage.library.refuse("umsatz", None, day=DAY, why="no")
    steps.run_step(stage.job, "release", "january")
    assert live(stage) == []


# --- N6 and S1. an objection without a known meaning must be about the word itself --------------------------

def objecting(tmp_path, people: list[str], message: str):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    for person in GERMANS:
        say(stage, person, UMSATZ, ASK)
        if person in people:
            say(stage, person, UMSATZ, message)
    run_with_yes(stage, "later")
    return stage


def test_an_objection_to_the_word_takes_it_back_and_tells_the_owner(tmp_path):
    stage = objecting(tmp_path, GERMANS[:2], "No, umsatz is not total sales")
    assert stored(stage, "corrected") == [("umsatz", "")] * 2
    assert live(stage) == []
    assert "does not know" in stage.job.blobs.get("owner/umsatz.germany.yaml").decode()


@pytest.fixture(scope="module")
def after_an_answer(tmp_path_factory):
    """Says one message, as a new person, right after an answer that read "umsatz" as total sales. Returns
    what was kept about it: the other meaning, "" for one the product does not know, or None."""
    stage = small_stage(tmp_path_factory.mktemp("objections"))
    learn_umsatz(stage)
    number = itertools.count()

    def said(message: str) -> str | None:
        person = f"o{next(number)}"
        before = Counter(stored(stage, "corrected"))
        assert say(stage, person, UMSATZ, ASK).answer.learned
        say(stage, person, UMSATZ, message)
        new = list((Counter(stored(stage, "corrected")) - before).elements())
        assert len(new) <= 1
        return new[0][1] if new else None
    yield said


@pytest.mark.parametrize("message", [
    "No, umsatz is not total sales",
    "umsatz does not mean total sales",
    "wrong, umsatz means the shop takings",
    "no that's not what umsatz means",
    "That's not what umsatz means here",
    "No, not umsatz as we use it",
    "No, that is not umsatz",
    "Um-Satz isn't total sales!",                                  # in any of its spellings
    "No, 'um satz' doesn't mean that",
    "No, by umsatz I mean the shop takings",
    "umsatz is something else",
    "umsatz is wrong",
])
def test_an_objection_that_names_the_word_counts(after_an_answer, message):
    assert after_an_answer(message) == ""


@pytest.mark.parametrize("message", [
    "No, I meant it as a chart",
    "I mean, great answer, thank you",
    "Not that again. I meant can you show it faster",
    "No, I meant my boss wants this",
    "No, I meant what shops sell on to shoppers, not our sales",   # the word is not named: say it
    "No, I meant sell-through",
    "No, that is wrong", "No.", "No, thanks, that is all",
    "No, I meant 2012", "No, I meant in France", "No, I meant by month", "No, I meant for Helmets",
    "No, I meant umsatz in Germany in 2012", "No, I meant umsatz, exactly that",
    "I don't want umsatz by month, not now",
    "No, I meant total sales", "No, umsatz means total sales",      # that is what it was read as
    "What does umsatz mean?", "Tell me what umsatz means for our shops",
    "umsatz is not loading", "umsatz is not total sales in France",
])
def test_a_remark_about_something_else_counts_for_nothing(after_an_answer, message):
    assert after_an_answer(message) is None


def test_an_objection_with_a_known_meaning_stays_as_it_was(after_an_answer):
    assert after_an_answer("No, I meant total gross margin in Germany in 2013") == "metric:total_gross_margin"


def test_one_person_alone_still_takes_nothing_back(tmp_path):
    stage = objecting(tmp_path, GERMANS[:1], "No, umsatz is not total sales")
    assert stored(stage, "corrected") and live(stage) == [("umsatz", "Germany", "country")]


def test_the_answer_says_how_to_object_and_that_way_counts(tmp_path, after_an_answer):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    told = ask_public(stage, ASK).assumptions[0]
    assert "'umsatz does not mean that'" in told and "a name I know" in told
    assert after_an_answer("umsatz does not mean that") == ""


# --- N7. only spellings with the same letters share people --------------------------------------------------

@pytest.mark.parametrize("rider", ["till umsatz", "e-umsatz", "umsatze"])
def test_a_near_word_needs_people_of_its_own(tmp_path, rider):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, ["x1", "x2"], ask=german(rider))
    run_with_yes(stage, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]
    assert not any(rider in stage.job.blobs.get(key).decode() for key in stage.job.blobs.keys(""))


def test_spellings_with_the_same_letters_share_their_people(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS[:3])
    ask_and_explain(stage, ["x1", "x2"], ask=german("um-satz"))
    run_with_yes(stage, "january")
    assert [row[0] for row in live(stage)] == ["um-satz", "umsatz"]


# --- N8. the product's own suggestion: only for measures and kinds of products ------------------------

def test_a_click_on_an_offered_place_shop_or_single_product_explains_nothing(tmp_path):
    stage = small_stage(tmp_path)
    offered = say(stage, "u1", UMSATZ, "total sales of sunitha in canada in 2013").answer.options
    assert offered, "the product offers its own guess here"
    say(stage, "u1", UMSATZ, offered[0]["rephrase"])
    say(stage, "u2", UMSATZ, "total sales of sunitha in canada in 2013")
    say(stage, "u2", UMSATZ, offered[0]["rephrase"].upper() + " ?")
    assert stored(stage, "meant") == stored(stage, "took") == []
    ask_and_explain(stage, ["u3"])
    assert stored(stage, "meant") == [("umsatz", SALES)]            # the person's own words still do


# --- N10. "forget everything" does what it can, and says what it could not ----------------------------------

@pytest.mark.parametrize("key", ["broken", "not set"])
def test_forget_everything_without_the_key_deletes_the_rest_and_says_so(tmp_path, key):
    from agentic_reporting.learning.learner import PersonKey

    def broken() -> str:
        raise ConnectionError("away")
    stage = small_stage(tmp_path)
    say(stage, "g0", UMSATZ, "remember that mtb means Mountain Bikes")
    ask_and_explain(stage, ["g0"])
    stage.learner.key = PersonKey(broken if key == "broken" else lambda: "")
    say(stage, "g0", UMSATZ, "forget everything")
    told = say(stage, "g0", UMSATZ, "yes").answer.text
    assert stage.deps.store.query("u:g0", "term", limit=10) == []
    assert "Deleted 1 saved term" in told and "could not reach" in told and "90 days" in told
    assert not told.startswith("Done") and "nothing" not in told


def test_paused_the_loop_forgets_and_does_nothing_else(tmp_path, monkeypatch):
    from session_helpers import AW

    from agentic_reporting.learning import learner
    stage = small_stage(tmp_path / "stage")
    learn_umsatz(stage)
    known = stage.deps.store.query(ORG, KIND, limit=200)
    monkeypatch.setenv("LEARNING_ENABLED", "paused")
    monkeypatch.setenv("LEARNING_STORE", stage.job.blobs.root.as_uri())
    monkeypatch.setenv("LEARNING_PERSON_KEY", stage.crowd["person_key"])
    stage.deps.learner = learner.learner_from_env(AW, lambda: stage.deps.store)
    answer = say(stage, "g0", UMSATZ | {"id": "new"}, ASK).answer
    assert answer.status == "not_understood" and answer.versions is None and answer.unknown == ["umsatz"]
    say(stage, "g0", UMSATZ | {"id": "new"}, KNOWN)
    assert stage.deps.store.query(ORG, KIND, limit=200) == known              # nothing new is saved
    say(stage, "g0", UMSATZ | {"id": "new"}, "forget everything")
    assert say(stage, "g0", UMSATZ | {"id": "new"}, "yes").answer.text.startswith("Done")
    assert 0 < len(stage.deps.store.query(ORG, KIND, limit=200)) < len(known)


# --- N12. the owner's memory keeps its first reason ---------------------------------------------------------

def test_the_first_reason_and_the_first_count_are_kept(tmp_path):
    word = UMSATZ | {"word": "takings-less-postage"}
    stage = small_stage(tmp_path, word, drafter=ScriptedDrafter({"words": [word]}, honest=False))
    ask_and_explain(stage, GERMANS, ask=german(word["word"]), word=word)
    run_with_yes(stage, "january")
    (memory,) = stage.job.blobs.keys("judged/")
    first = json.loads(stage.job.blobs.get(memory))
    ask_and_explain(stage, ["n1", "n2"], ask=german(word["word"]), word=word)
    run_with_yes(stage, "february")
    assert json.loads(stage.job.blobs.get(memory)) == first
    assert "how a number is worked out" in first["why"] and first["people"] == 8


def test_a_good_question_is_still_an_explanation(tmp_path):
    stage = small_stage(tmp_path)
    say(stage, "g1", UMSATZ, ASK)
    say(stage, "g1", UMSATZ, KNOWN)
    assert stored(stage, "meant") == [("umsatz", SALES)]
