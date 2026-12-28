"""A sign such as "%" makes another word: "GM" and "GM%" are two measures, never one spelling (ADR-0046)."""

from __future__ import annotations

import pytest
from learning_helpers import GERMANS, UMSATZ, ask_and_explain, small_stage
from session_helpers import AW, needs_aw

from agentic_reporting.learning import reading
from agentic_reporting.learning.grouping import Item, slug
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.routing import judge_draft
from agentic_reporting.learning.targets import vocabulary_of
from agentic_reporting.learning.words import bare, find_word, unknown_phrases, word_key
from eval.learning_crowd import say

pytestmark = needs_aw
MARGIN, PERCENT = "metric:total_gross_margin", "metric:gross_margin_pct"


@pytest.mark.parametrize(("one", "other"), [
    ("GM", "GM%"), ("GM", "GM %"), ("GM", "GM‰"), ("umsatz", "umsatz+"), ("orders", "#orders"),
    ("umsatz", "€umsatz"), ("PL", "P&L"), ("etail", "etail#"),
])
def test_a_sign_is_part_of_the_word(one, other):
    assert word_key(one) != word_key(other) and bare(one) != bare(other)
    assert slug(bare(one), None) != slug(bare(other), None)


def test_a_space_before_the_percent_sign_changes_nothing():
    assert word_key("Margin%") == word_key("margin %") == word_key("margins%")


def test_the_whole_word_comes_back_with_its_sign():
    for question, typed in (("What was GM% in France?", "GM%"), ("What was GM % in France?", "GM %"),
                            ("What was #zorp in France?", "#zorp")):
        assert [word.text for word in unknown_phrases(question, ["gm", "zorp"])] == [typed]
        assert find_word(question, word_key(typed)).text == typed


@pytest.mark.parametrize("question", [
    "What was umsatz% in Germany?", "What was umsatz % in Germany?", "What was #umsatz in Germany?",
    "What was umsatz/unit in Germany?", "What was umsatz / unit in Germany?", "What was umsatz+ in Germany?",
    "What was non-umsatz in Germany?", "What was umsatz_pct in Germany?", "What was R&umsatz in Germany?",
    "What was umsatz-x in Germany?", "mail umsatz@example.org", "see umsatz.example.org",
])
def test_a_word_is_not_found_where_a_sign_makes_it_another(question):
    assert find_word(question, "umsatz") is None


@pytest.mark.parametrize("question", [
    "umsatz", "Umsatz?", "What was 'umsatz' in Germany?", "What was umsatz, please?", "(umsatz)",
    "Show umsatz: by month", "What were umsatz's months?", "umsatz... in Germany", "Germany — umsatz!",
])
def test_ordinary_punctuation_changes_no_word(question):
    assert find_word(question, "umsatz") is not None


def test_a_learned_amount_is_not_read_into_its_percentage():
    name = LearnedName(word="gm", typed="GM", target=MARGIN, country="Germany", stage="country", people=8,
                       since="2027-01-01")
    version = NamesVersion(version=1, run="t", day="2027-01-01", based_on=0, why="t", names=(name,))
    names = reading.PersonalNames.of(version, load_policy(), None)
    assert names.read("What was GM in Germany in 2013?", vocabulary_of(AW)).used
    for question in ("What was GM% in Germany in 2013?", "What was GM % in Germany in 2013?"):
        assert not names.read(question, vocabulary_of(AW)).used


def test_the_two_forms_are_saved_as_two_words(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS[:1], "What was GM in Germany in 2013?",
                    "What was total gross margin in Germany in 2013?")
    ask_and_explain(stage, GERMANS[1:2], "What was GM% in Germany in 2013?",
                    "What was gross margin percent in Germany in 2013?")
    saved = {(s.word, s.typed, s.meaning) for s in stage.learner.signals.read_all()}
    assert saved == {("gm", "GM", MARGIN), ("gm %", "GM%", PERCENT)}


def test_a_translation_that_is_the_things_own_name_is_no_doubt():
    """"gross margin percent" holds a formula word, and it is what the product itself calls the thing."""
    item = Item(id="x", word="gm %", typed="GM%", country="Germany", family="gm %", own_people=8,
                meanings={PERCENT: 8})
    for english, route in (("gross margin percent", "safe"), ("net margin percent", "owner")):
        draft = Draft(in_english=english, kind="new_name", target=PERCENT)
        assert judge_draft(item, draft, vocabulary_of(AW), load_policy()).route == route


def test_an_objection_to_one_form_says_nothing_about_the_other(tmp_path):
    from agentic_reporting.learning.evidence import objects
    asked = "What was GM in Germany in 2013?"
    used = {"typed": "GM", "target": MARGIN}
    assert objects("GM does not mean that", used, asked, vocabulary_of(AW))
    assert not objects("GM% does not mean that", used, asked, vocabulary_of(AW))
    assert objects("GM% does not mean that", used | {"typed": "GM%"}, asked, vocabulary_of(AW))


def test_the_thread_keeps_the_sign(tmp_path):
    stage = small_stage(tmp_path)
    assert say(stage, "g1", UMSATZ, "What was GM% in Germany in 2013?").answer.status == "not_understood"
