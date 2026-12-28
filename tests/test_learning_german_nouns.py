"""In German every noun has a capital letter. For a question about Germany a capital alone is no sign of a
person's name, for one single word. Every other sign of a name stays (ADR-0046)."""

from __future__ import annotations

import pytest
from learning_helpers import UMSATZ, small_stage
from session_helpers import needs_aw

from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.words import TypedWord, reason_not_to_save
from eval.learning_crowd import say

pytestmark = needs_aw
POLICY = load_policy()


def german(question: str, word: str) -> str | None:
    start = question.index(word)
    typed = TypedWord(word, start, start + len(word))
    return reason_not_to_save(typed, question, POLICY.first_names, POLICY.capital_nouns)


def test_only_germany_has_the_rule_today():
    assert POLICY.capital_nouns.countries == frozenset({"Germany"})


@pytest.mark.parametrize(("question", "word"), [
    ("What were total sales of Zubehör in Germany in 2013?", "Zubehör"),
    ("How many Aufträge in Germany in 2013?", "Aufträge"),
    ("What was the Weihnachtsgeschäft in Germany in 2013?", "Weihnachtsgeschäft"),
    ("What were total sales of Trikots in Germany in 2013?", "Trikots"),       # a plural, no possessive
    ("What was Müller in Germany in 2013?", "Müller"),       # accepted by the owner: a surname alone
])
def test_one_capitalised_word_may_be_saved_for_germany(question, word):
    assert german(question, word) is None


@pytest.mark.parametrize(("question", "word"), [
    ("What were total sales of Herr Müller in Germany?", "Herr Müller"),
    ("What were total sales of Herr Müller in Germany?", "Müller"),
    ("What were total sales of Frau Müller in Germany?", "Müller"),
    ("What were total sales of Fräulein Müller in Germany?", "Müller"),
    ("What were total sales of Dr. Müller in Germany?", "Müller"),
    ("What were total sales of Doktor Müller in Germany?", "Müller"),
    ("What was Anna in Germany in 2013?", "Anna"),
    ("What was Jürgen in Germany in 2013?", "Jürgen"),                         # listed without its dots
    ("What was Sabine in Germany in 2013?", "Sabine"),
    ("What was Hans Müller in Germany in 2013?", "Hans Müller"),
    ("What was Schmidt-Müller in Germany in 2013?", "Schmidt-Müller"),
    ("What was Großer Müller in Germany in 2013?", "Großer Müller"),
    ("What were Müllers sales in Germany in 2013?", "Müllers"),
    ("What did Müllers sell in Germany in 2013?", "Müllers"),
    ("What were Müller's sales in Germany in 2013?", "Müller"),
    ("What were Müller’s sales in Germany in 2013?", "Müller’s"),
    ("Total sales of my Müller in Germany", "Müller"),
    ("Total sales of mein Müller in Germany", "Müller"),
    ("Total sales of Meiner Müller in Germany", "Müller"),
    ("Total sales of seinem Müller in Germany", "Müller"),
    ("Total sales of ihr Müller in Germany", "Müller"),
    ("Total sales of a shop namens Müller in Germany", "Müller"),
    ("the shop heißt Müller in Germany", "Müller"),
    ("the shop heisst Müller in Germany", "Müller"),
    ("Total sales of Kunde Müller in Germany", "Müller"),
    ("Total sales of mein müller in Germany", "müller"),                       # in small letters too
    ("What was jürgen in Germany in 2013?", "jürgen"),
])
def test_every_other_sign_of_a_name_stays_for_germany(question, word):
    assert german(question, word) == "name"


@pytest.mark.parametrize(("question", "word", "reason"), [
    ("mail Müller@example.org about Germany", "Müller", "number or address"),
    ("see www.Müller.example in Germany", "Müller", "number or address"),
    ("sales of Auftrag 44871 in Germany", "Auftrag 44871", "number or address"),
])
def test_addresses_and_numbers_stay_out_for_germany(question, word, reason):
    assert german(question, word) == reason


# --- the whole way: what is stored ----------------------------------------------------------------------

def saved(tmp_path, asked: str, then: str) -> list[tuple]:
    stage = small_stage(tmp_path)
    say(stage, "g1", UMSATZ, asked)
    say(stage, "g1", UMSATZ, then)
    return sorted((s.typed, s.country) for s in stage.learner.signals.read_all())


@pytest.mark.parametrize(("word", "asked", "then"), [
    ("Zubehör", "What were total sales of {} in {} in 2013?",
     "What were total sales of Accessories in {} in 2013?"),
    ("Aufträge", "How many {} in {} in 2013?", "How many orders in {} in 2013?"),
])
def test_a_german_noun_is_stored_for_germany_and_not_for_france(tmp_path, word, asked, then):
    for country, kept in (("Germany", [(word, "Germany")]), ("France", [])):
        assert saved(tmp_path / country, asked.format(word, country), then.format(country)) == kept


@pytest.mark.parametrize("place", [" in Germany and France", ""])
def test_the_rule_needs_a_question_about_germany_alone(tmp_path, place):
    asked = f"What were total sales of Zubehör{place} in 2013?"
    assert saved(tmp_path, asked, asked.replace("Zubehör", "Accessories")) == []


@pytest.mark.parametrize("name", ["Herr Müller", "Anna", "Hans Müller"])
def test_a_persons_name_is_not_stored_for_germany(tmp_path, name):
    asked = "What were total sales of {} in Germany in 2013?"
    assert saved(tmp_path, asked.format(name), asked.format("Accessories")) == []


def test_a_possessive_is_not_stored_for_germany(tmp_path):
    assert saved(tmp_path, "What were Müllers total sales in Germany in 2013?",
                 "What were Accessories total sales in Germany in 2013?") == []
