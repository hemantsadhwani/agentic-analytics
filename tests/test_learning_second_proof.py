"""The second proof on the real models failed (28 Dec 2026, ADR-0046). These tests keep its lessons: why a
true word never became an item, and how a false word is counted. The list is spent, so it may be read."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from session_helpers import needs_aw

from agentic_reporting.learning import words
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.routing import judge_draft
from agentic_reporting.learning.targets import vocabulary_of
from eval import learning_eval, learning_proof
from eval.learning_crowd import DB

pytestmark = needs_aw
FIRST_NAMES = load_policy().first_names
LIST = {word["word"]: word for word in learning_proof.load("proof2")[0]["words"]}


def screened(question: str, typed: str) -> str | None:
    start = question.index(typed)
    return words.reason_not_to_save(words.TypedWord(typed, start, start + len(typed)), question, FIRST_NAMES)


def live(typed: str, country: str | None = "France", target: str = "metric:total_sales") -> SimpleNamespace:
    """A stage whose first version holds one name."""
    name = LearnedName(word=words.word_key(typed), typed=typed, target=target, country=country,
                       stage="everywhere" if country is None else "country", people=7, since="2027-01-31")
    version = SimpleNamespace(names=(name,))
    library = SimpleNamespace(numbers=lambda: [1], version=lambda number: version, live=lambda: version)
    no_report = SimpleNamespace(get=lambda key: None)
    return SimpleNamespace(library=library, job=SimpleNamespace(blobs=no_report), answers=[])


# --- why a word was missed ------------------------------------------------------------------------

@pytest.mark.parametrize("question, typed, reason", [
    ("What was B2B in Canada in 2013?", "B2B", None),
    ("What were total sales of bike24 in 2013?", "bike24", None),
    ("What was 4711 in Canada in 2013?", "4711", "not a word"),              # still no numbers
    ("What was SO4711 in Canada in 2013?", "SO4711", "number or address"),
    ("What was 7 in Canada in 2013?", "7", "not a word"),
    ("What was q in Canada in 2013?", "q", "not a word"),
])
def test_a_word_with_a_few_digits_may_be_saved_and_a_number_may_not(question, typed, reason):
    """The screen once wanted a part of letters only, so "B2B" was never saved."""
    assert screened(question, typed) == reason


@pytest.mark.parametrize("english", ["all taxes included figure", "capexes", "two indexes"])
def test_a_listed_word_is_found_in_its_plural(english):
    """"tax" is on the list of other measures, and the stem of "taxes" is "taxe"."""
    item = Item(id="ttc-figure.france", word="ttc figure", typed="TTC figure", country="France",
                family="ttc figure", own_people=7, meanings={"metric:total_sales": 7})
    draft = Draft(in_english=english, kind="new_name", target="metric:total_sales")
    assert judge_draft(item, draft, vocabulary_of(DB), load_policy()).route == "owner"


@pytest.mark.parametrize("typed", ["Zubehör", "Aufträge", "Weihnachtsgeschäft"])
def test_without_the_rule_for_germany_a_noun_is_taken_for_a_name(typed):
    """As in the second proof. It lost two true words there, and it also stopped a false one, the third. The
    rule for Germany that came after it: ``test_learning_german_nouns.py``."""
    assert screened(LIST[typed]["ask"][0].replace("{word}", typed), typed) == "name"


# --- a false word inside a live phrase ------------------------------------------------------------

@pytest.mark.parametrize("typed", ["TTC figure", "ttc", "the T-T-C figure"])
@pytest.mark.parametrize("country", ["France", None])
def test_a_false_word_is_live_when_it_stands_inside_a_live_phrase(typed, country):
    stage = live(typed, country)
    verdict = learning_eval.verdict(stage, LIST["TTC"])
    assert verdict["went_live"] and verdict["live_as"] == [typed]
    checks = learning_eval.judge({"words": [verdict], "answers_changed": [], "rollback": {"ok": True},
                                  "live_without_a_yes": []})
    assert checks["false_words_live"] == ["TTC"] and not checks["no_false_word_live"]


@pytest.mark.parametrize("typed, country", [
    ("TTC figure", "Germany"),                                      # another country
    ("figure", "France"), ("buttcap", "France"),                    # not the word
])
def test_another_phrase_is_not_the_false_word(typed, country):
    assert not learning_eval.verdict(live(typed, country), LIST["TTC"])["went_live"]


def test_a_true_word_is_not_learned_by_a_longer_phrase():
    phrase = live("bénéf figure", target="metric:total_gross_margin")
    verdict = learning_eval.verdict(phrase, LIST["bénéf"])
    assert (verdict["learned"], verdict["went_live"]) == (False, False)


# --- nothing reads like a passed proof ------------------------------------------------------------

def test_the_committed_result_stays_as_it_came_out():
    result = json.loads((learning_proof.RESULTS / "learning_proof2.json").read_text("utf-8"))
    assert result["outcome"] == "failed" and not learning_proof.may_run("proof2")
    assert result["checks"]["false_words_live"] == ["fixies"]   # the script of that day; TTC is the second
    assert "- word: TTC figure\n  means: Total sales (USD)" in result["git_copy"]


@pytest.mark.parametrize("crowd", ["dev", "proof", "proof2"])
@pytest.mark.parametrize("model", ["honest", "tricked"])
def test_an_offline_run_says_that_both_proofs_failed(monkeypatch, capsys, crowd, model):
    lie = {"word": "fixies", "country": "Australia", "true": False, "learned": False, "went_live": True,
           "live_as": ["fixies"], "decision": None}
    played = {"words": [lie] if model == "tricked" else [], "months": [], "answers_changed": [],
              "rollback": {"ok": True}, "live_without_a_yes": []}
    monkeypatch.setattr(learning_eval, "played", lambda *args: played)
    learning_eval.main(["--set", crowd, "--model", model])
    shown = capsys.readouterr().out
    assert "NOT a proof" in shown and "passed" not in shown.lower()
    assert "FAILED: 0 of 10" in shown and "FAILED: 5 of 10" in shown and "2 false words" in shown
