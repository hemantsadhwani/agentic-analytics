"""What a person sees of a word that waits, and the commands that answer it (ADR-0046, way A)."""

from __future__ import annotations

import pytest
import yaml
from learning_helpers import (
    GERMANS,
    SPLIT_PHRASE,
    UMSATZ,
    ask_and_explain,
    person,
    release,
    say_yes_to_all,
    small_stage,
)
from session_helpers import needs_aw

from agentic_reporting.learning import asking, steps
from agentic_reporting.learning.__main__ import main
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.targets import vocabulary_of
from eval.learning_crowd import DB, say

pytestmark = needs_aw
SALES = "metric:total_sales"
ROADS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Road Bikes"


def name(word: str, target: str, country: str | None = "Germany", **more) -> LearnedName:
    return LearnedName(**{"word": word, "typed": word, "target": target, "country": country, "stage": "trial",
                          "percent": 25, "people": 8, "since": "2027-01-01", "item": word} | more)


def paper(one: LearnedName, meant: dict[str, int] | None = None) -> dict:
    evidence = asking.Evidence(meant or {one.target: 8})
    return asking.waiting_word(one, evidence, vocabulary_of(DB), "2027-01-31").paper


@pytest.fixture
def waits(tmp_path, monkeypatch):
    """One run has asked about "umsatz"; the command line looks at the same store."""
    stage = small_stage(tmp_path / "stage")
    ask_and_explain(stage, GERMANS)
    steps.run_all(stage.job, "january")
    monkeypatch.setenv("LEARNING_STORE", stage.job.blobs.root.as_uri())
    return stage


# --- the paper ----------------------------------------------------------------------------------------

def test_the_paper_says_what_the_thing_is_and_what_it_is_not():
    sales, roads = paper(name("ttc", SALES)), paper(name("fixies", ROADS, "Australia"))
    assert "before tax" in sales["which_is"] and "Total orders" in sales["it_is_not"]
    assert "Total sales (USD)" not in sales["it_is_not"]
    assert roads["which_is"] == "one product subcategory, part of Bikes"
    assert roads["it_is_not"] == ["Mountain Bikes", "Touring Bikes"]


def test_the_paper_shows_each_part_of_a_phrase_alone():
    """"TTC figure" went live in the second proof, and nobody had looked at "TTC" by itself."""
    parts = paper(name(SPLIT_PHRASE, SALES))["each_part_alone"]
    assert parts == {"TTC": "the product does not know this", "sales": "Total sales (USD)"}
    assert "each_part_alone" not in paper(name("umsatz", SALES))


def test_the_paper_shows_who_disagreed_and_who_gets_it():
    seen = paper(name("umsatz", SALES), {SALES: 7, "metric:total_orders": 1})
    assert seen["what_they_picked"] == {"Total sales (USD)": 7, "Total orders": 1}
    assert "ask about Germany" in seen["who_gets_it"] and "25%" in seen["who_gets_it"]


def test_the_text_is_built_to_help_to_say_no(waits):
    (word,) = waits.job.library.waiting()
    text = asking.as_text(word)
    comment = " ".join(line[2:] for line in text.splitlines() if line.startswith("# "))
    assert "In doubt, say no" in comment and "its yes is no second opinion" in comment
    body = yaml.safe_load(text)
    assert list(body)[-2:] == ["to_say_no", "to_say_yes"]
    assert body["example"] == {"somebody_asks": "What was umsatz in Germany in 2013?",
                               "and_gets_the_answer_to": "What was total sales in Germany in 2013?"}


def test_the_paper_holds_nobody_and_no_number_from_the_sales(waits):
    (word,) = waits.job.library.waiting()
    text = asking.as_text(word)
    codes = {signal.person for signal in waits.learner.signals.read_all()}
    assert not any(who in text for who in [*GERMANS, *codes])
    numbers = {value for value in word.paper.values() if isinstance(value, int | float)}
    assert numbers == {8}                                         # the count of people, and nothing else


# --- the commands -------------------------------------------------------------------------------------

def test_a_yes_is_given_under_the_id_that_was_shown(waits, capsys):
    assert main(["waiting"]) == 0
    shown = capsys.readouterr().out
    word = waits.job.library.waiting()[0]
    assert f"yes {word.id} --by" in shown and "1 words wait" in shown
    assert main(["yes", word.id, "--by", "Asha", "--why", "the usual word"]) == 0
    told = capsys.readouterr().out
    assert "Nobody gets the word yet" in told and "by Asha" in told
    assert waits.job.library.live().names == ()
    assert steps.run_all(waits.job, "february")["released"] is True


def test_a_no_keeps_the_word_out_for_good(waits, capsys):
    word = waits.job.library.waiting()[0]
    assert main(["no", word.id, "--by", "Asha", "--why", "orders, not sales"]) == 0
    assert "orders, not sales (no by Asha)" in capsys.readouterr().out
    ask_and_explain(waits, GERMANS)
    steps.run_all(waits.job, "february")
    assert waits.job.library.waiting() == [] and say_yes_to_all(waits) == []
    assert steps.run_all(waits.job, "march")["released"] is False


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_an_answer_needs_a_known_id_a_name_and_a_reason(waits, capsys, answer):
    word = waits.job.library.waiting()[0]
    assert main([answer, "umsatz.germany.000000", "--by", "Asha", "--why", "w"]) == 1
    assert "no word waits" in capsys.readouterr().err
    for given in (["--why", "w"], ["--by", "Asha"]):
        with pytest.raises(SystemExit):
            main([answer, word.id, *given])
    if answer == "yes":                                           # a no is easy: any reason will do
        assert main([answer, word.id, "--by", "Asha", "--why", ""]) == 1
        assert main([answer, word.id, "--by", " ", "--why", "w"]) == 1
    assert len(waits.job.library.waiting()) == 1


# --- every country is a question of its own -----------------------------------------------------------

def test_a_word_for_every_country_waits_for_its_own_yes(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, *(name("umsatz", SALES, country, stage="country", percent=100, people=6,
                          since="2026-01-01") for country in ("Germany", "France")))
    for first, country in ((0, "Germany"), (6, "France")):
        for number in range(first, first + 6):
            say(stage, f"e{number}", UMSATZ | {"id": country}, f"What was umsatz in {country} in 2013?")
    assert steps.run_all(stage.job, "a")["released"] is False
    (word,) = stage.job.library.waiting()
    assert word.everywhere and word.paper["who_gets_it"].startswith("everybody, in every country")
    assert all(country in word.paper["who_gets_it"] for country in ("Germany", "France"))
    steps.run_all(stage.job, "b")
    assert len(stage.job.library.waiting()) == 1                  # asked once
    person(stage).say_yes(word.id, by="Asha", day="2027-02-01", why="the same everywhere")
    steps.run_all(stage.job, "c")
    assert [n.country for n in stage.library.live().names if n.stage == "everywhere"] == [None]
