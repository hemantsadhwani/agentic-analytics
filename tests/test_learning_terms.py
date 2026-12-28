"""Why true words were lost in the third proof, each repair as a test (ADR-0046). None of its words here."""

from __future__ import annotations

import pytest
from learning_helpers import UMSATZ, ask_and_explain, run_with_yes, small_stage
from session_helpers import needs_aw

from agentic_reporting.learning.grouping import group, uses_of
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.signals import KIND, Signal
from agentic_reporting.store.base import ORG
from eval.learning_crowd import say

pytestmark = needs_aw
ROAD = "value:DimProductSubcategory.EnglishProductSubcategoryName=Road Bikes"
SOCKS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Socks"
HELMETS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Helmets"


def stored(stage) -> list[tuple]:
    records = [body for _, body in stage.deps.store.query(ORG, KIND, limit=200)]
    return [(r["event"], r["typed"], r["meaning"]) for r in records]


def taught(folder, asked: str, then: str) -> list[tuple]:
    stage = small_stage(folder)
    ask_and_explain(stage, ["u1"], ask=asked, then=then)
    return stored(stage)


@pytest.mark.parametrize(("asked", "then", "term", "meant"), [
    ("What were total sales of RBs in Canada in 2013?",
     "What were total sales of Road Bikes in Canada in 2013?", "RBs", ROAD),
    ("What were zorbel orders in Canada in 2013?", "What were internet orders in Canada in 2013?",
     "zorbel orders", "metric:internet_orders"),
    ("What were total zorbel sales in Canada in 2013?", "What were reseller sales in Canada in 2013?",
     "zorbel sales", "metric:reseller_sales"),
    ("How many units of zorbel and quimp in Canada in 2013?", "How many units of Socks in Canada in 2013?",
     "zorbel and quimp", SOCKS),
    ("What was bottom line in Canada in 2013?", "What was total gross margin in Canada in 2013?",
     "bottom line", "metric:total_gross_margin"),
])
def test_the_whole_term_is_what_a_person_explains(tmp_path, asked, then, term, meant):
    assert taught(tmp_path, asked, then) == [("meant", term, meant)]


@pytest.mark.parametrize(("asked", "then"), [
    # the unknown word was only left out: the product had read "sales" already
    ("What were zorbel sales in Canada in 2013?", "What were total sales in Canada in 2013?"),
    # two unknown things, two known things: nobody can say which is which
    ("How many units of zorbel and quimp in Canada in 2013?",
     "How many units of Socks and Helmets in Canada in 2013?"),
    # somebody's name stands in it
    ("What was salary of ann lee in 2013?", "What were total sales in 2013?"),
    # another year: it is another question
    ("What was bottom line in Canada in 2013?", "What was total gross margin in Canada in 2012?"),
])
def test_what_explains_nothing_still_teaches_nothing(tmp_path, asked, then):
    assert taught(tmp_path, asked, then) == []


def test_a_short_form_in_the_plural_is_not_a_name_and_a_name_still_is(tmp_path):
    then = "What were total sales of Socks in Canada in 2013?"
    assert taught(tmp_path / "a", "What were total sales of Zorbels in Canada in 2013?", then) == []
    assert taught(tmp_path / "b", "What were total sales of ZQs in Canada in 2013?", then) == [
        ("meant", "ZQs", SOCKS)]


# --- our own suggestion ---

def signal(event: str, person: str, meaning: str, day: str = "2027-01-01") -> Signal:
    return Signal(event, "helmos", person, day, meaning, "Canada")


def test_a_suggestion_somebody_took_counts_and_is_counted_apart():
    signals = [signal("took", "p1", HELMETS), signal("took", "p2", HELMETS), signal("meant", "p3", HELMETS)]
    (item,) = group([*uses_of(signals).values()], load_policy().settings)
    assert (item.agreeing, item.only_took) == (3, 2)


@pytest.mark.parametrize("days", [("2027-01-01", "2027-01-02"), ("2027-01-02", "2027-01-01")])
def test_a_persons_own_words_count_before_a_suggestion_they_took(days):
    signals = [signal("took", "p1", HELMETS, days[0]), signal("meant", "p1", SOCKS, days[1])]
    (item,) = group([*uses_of(signals).values()], load_policy().settings)
    assert (item.meanings, item.only_took) == ({SOCKS: 1}, 0)


def test_the_paper_says_how_many_only_took_our_suggestion(tmp_path):
    asked = "What were total sales of helmetos in Canada in 2013?"
    stage = small_stage(tmp_path)
    offered = [option["rephrase"] for option in say(stage, "u0", UMSATZ, asked).answer.options]
    then = "What were total sales of Helmets in Canada in 2013?"
    assert then in offered, "the product offers the right thing here"
    ask_and_explain(stage, ["u1", "u2", "u3", "u4"], ask=asked, then=then)
    from agentic_reporting.learning import steps
    steps.run_all(stage.job, "january")
    (waiting,) = stage.job.library.waiting()
    assert waiting.paper["different_people_who_explained_it"] == 4
    assert waiting.paper["of_them_only_took_our_own_suggestion"] == 4


# --- the trial ---

def test_a_word_whose_people_were_not_drawn_does_not_stay_a_trial_for_good(tmp_path):
    from agentic_reporting.learning.names import LearnedName
    half = LearnedName(word="umsatz", typed="umsatz", target="metric:total_sales", country="Germany",
                       stage="trial", percent=50, people=4, since="2027-01-01")
    code = small_stage(tmp_path / "codes").learner._code
    people = [name for name in (f"g{n}" for n in range(200)) if not half.seen_by(code(name))][:5]
    stage, stages = small_stage(tmp_path / "play"), []
    for month in range(6):
        ask_and_explain(stage, people)
        run_with_yes(stage, f"month-{month}")
        stage.now[0] += 31 * 86400
        stages += [(name.stage, name.percent) for name in stage.library.live().names]
    assert ("trial", 100) in stages and stages[-1] == ("country", 100)
