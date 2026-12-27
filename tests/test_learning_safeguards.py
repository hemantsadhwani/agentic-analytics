"""What an independent review found in the learning loop, each as a test that failed first (ADR-0046).

The numbers in the headings are the review's own (28 Dec 2026).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from learning_helpers import (
    ASK,
    GERMANS,
    KNOWN,
    MONTH,
    UMSATZ,
    ask_and_explain,
    learn_umsatz,
    release,
    small_stage,
)
from session_helpers import needs_aw

from agentic_reporting.learning import steps
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.signals import KIND
from agentic_reporting.store.base import ORG
from eval.learning_crowd import CodeSQL, ScriptedDrafter, _free, ask_public, say

pytestmark = needs_aw
SALES, MARGIN = "metric:total_sales", "metric:total_gross_margin"
MARGIN_ASK = "What was total gross margin in Germany in 2013?"
SELL_IN = UMSATZ | {"word": "sell-in", "country": "France"}


class AllNear:
    """An embedder that finds all words the same: the worst case for joining spellings."""

    def embed_with_cost(self, texts, *, kind):
        return [[1.0, 0.0] for _ in texts], 0.0


def live(stage) -> list[tuple]:
    return sorted(((n.typed, n.country, n.stage, n.percent) for n in stage.library.live().names),
                  key=repr)


def report(stage, run: str) -> dict:
    return json.loads(stage.job.blobs.get(f"runs/{run}/report.json"))


def everything_in_files(stage) -> str:
    return "\n".join(stage.job.blobs.get(key).decode("utf-8") for key in stage.job.blobs.keys(""))


def records(stage) -> list[dict]:
    return [body for _, body in stage.deps.store.query(ORG, KIND, limit=200)]


def german(word: str) -> str:
    return f"What was {word} in Germany in 2013?"


# --- 1. a spelling lives on its own evidence -----------------------------------------------------------

def test_a_spelling_nobody_explained_is_not_released_with_a_near_one(tmp_path):
    stage = small_stage(tmp_path)
    stage.job.embedder = AllNear()
    ask_and_explain(stage, GERMANS)
    say(stage, "x1", UMSATZ, german("absatz"))
    ask_public(stage, german("absatz"))
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]


def test_one_account_is_not_enough_for_a_second_spelling(tmp_path):
    stage = small_stage(tmp_path)
    stage.job.embedder = AllNear()
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, ["x1"], ask=german("absatz"))
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]


@pytest.mark.parametrize("rider", ["umsatz admin", "umsatz net", "umsatz-minus"])
def test_a_doubtful_spelling_does_not_hold_back_a_good_one(tmp_path, rider):
    stage = small_stage(tmp_path)
    stage.job.embedder = AllNear()
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, ["x1", "x2"], ask=german(rider))
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]


class SuspectsOneWord(ScriptedDrafter):
    """The model finds something wrong with "absatz" only."""

    def complete(self, **call):
        if "absatz" in json.loads(call["messages"][-1]["content"])["words"]:
            return _free(self, Draft(kind="new_metric", reason="another measure"))
        return super().complete(**call)


def test_the_models_doubt_about_one_spelling_stays_with_it(tmp_path):
    crowd = {"words": [UMSATZ]}
    stage = small_stage(tmp_path, drafter=SuspectsOneWord(crowd, honest=False))
    stage.job.embedder = AllNear()
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, ["x1", "x2", "x3"], ask=german("absatz"))
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]


# --- 2. as little as works is stored --------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "what did priyanka venkataraman buy in france in 2013",
    "how much did hemanth kumar sell in germany",
    "sales of customer rajiv malhotra in canada in 2013",
    "is venkat getting fired in germany",
    "what is the salary of lakshmi narayanan",
    "total sales to dupont de nemours family in france",
    "ventes de 王伟 en france",
    "total sales in france for my wife sunitha",
    "total sales in france for hiv-positive customers",
])
def test_a_word_nobody_explained_is_not_stored(tmp_path, question):
    stage = small_stage(tmp_path)
    say(stage, "u1", UMSATZ, question)
    ask_public(stage, question)
    assert records(stage) == []


@pytest.mark.parametrize(("question", "then"), [
    ("what did priyanka venkataraman buy in france in 2013", "what were total sales in france in 2013"),
    ("what is the salary of lakshmi narayanan", "what is the total sales"),
    ("total sales in france for my wife sunitha", "total sales in france for helmets"),
    ("ventes de 王伟 in france in 2013", "total sales in france in 2013"),
    ("what were rajiv malhotra sales in canada in 2013", "what were total sales in canada in 2013"),
])
def test_a_phrase_that_is_not_one_term_is_not_stored_even_when_explained(tmp_path, question, then):
    stage = small_stage(tmp_path)
    say(stage, "u1", UMSATZ, question)
    say(stage, "u1", UMSATZ, then)
    assert records(stage) == []


def test_an_explained_term_of_two_words_is_stored(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, ["u1"], ask=german("till takings"))
    assert [(r["event"], r["typed"]) for r in records(stage)] == [("meant", "till takings")]


def test_a_run_writes_no_word_of_fewer_than_four_accounts(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, ["x1", "x2", "x3"], ask=german("zorp"))
    steps.run_all(stage.job, "january")
    assert "umsatz" in everything_in_files(stage) and "zorp" not in everything_in_files(stage)


# --- 3. the paid test asks with the new word -------------------------------------------------------------

class Recording(CodeSQL):
    """Counts the questions it is asked, and answers some calls wrong."""

    def __init__(self, wrong_calls=(), cost: float = 0.0) -> None:
        self.asked, self.wrong_calls, self.cost = 0, wrong_calls, cost

    def complete(self, **call):
        self.asked += 1
        reply = super().complete(**call)
        if self.asked in self.wrong_calls:
            sql = reply.parsed.sql.rstrip(";") + " LIMIT 0"
            reply = _free(self, reply.parsed.model_copy(update={"sql": sql}))
        return reply.model_copy(update={"cost_usd": self.cost})


def two_words(tmp_path) -> object:
    helmets = {"id": "w2", "word": "casques", "country": "France", "true": True, "people": GERMANS}
    stage = small_stage(tmp_path, UMSATZ, helmets)
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, GERMANS, "What were total sales of casques in France in 2013?",
                    "What were total sales of Helmets in France in 2013?", helmets)
    return stage


def test_every_new_word_is_asked_and_the_answer_is_the_known_one(tmp_path, monkeypatch):
    stage, asked = two_words(tmp_path), []
    real = steps.paid.ask_for_rows

    def recorded(question, *args):
        asked.append(question)
        return real(question, *args)
    monkeypatch.setattr(steps.paid, "ask_for_rows", recorded)
    stage.job.asker = Recording()
    steps.run_all(stage.job, "january")
    assert any("umsatz" in q for q in asked) and any("casques" in q for q in asked)
    assert any("total sales in Germany" in q for q in asked) and any("Helmets" in q for q in asked)
    assert len(live(stage)) == 2


def test_an_unstable_answer_is_asked_again_and_blocks_nothing(tmp_path):
    stage = two_words(tmp_path)
    stage.job.asker = Recording(wrong_calls=(2,))
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["casques", "umsatz"]


def test_a_word_that_keeps_failing_is_dropped_alone(tmp_path, monkeypatch):
    stage, real = two_words(tmp_path), steps.paid.ask_for_rows

    def wrong_for_one(question, *args):
        rows, cost = real(question, *args)
        return (["answered", [[1]]] if "umsatz" in question else rows), cost
    monkeypatch.setattr(steps.paid, "ask_for_rows", wrong_for_one)
    stage.job.asker = Recording()
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["casques"]
    assert "umsatz" in report(stage, "january")["refused"]["umsatz.germany"]


def test_a_run_stops_paying_at_its_cap_and_the_word_waits(tmp_path):
    stage = two_words(tmp_path)
    stage.job.asker = Recording(cost=1.0)
    steps.run_all(stage.job, "january")
    assert stage.job.asker.asked <= 2                       # the cap sees the real cost of each call
    assert len(live(stage)) <= 1 and stage.job.blobs.keys("owner/") == []


def test_a_run_takes_only_a_share_of_what_people_may_spend_today(tmp_path):
    from agentic_reporting.day_budget import MemoryBudget
    stage = two_words(tmp_path)
    stage.job.budget = MemoryBudget(10, 0.20)
    stage.job.asker = Recording(cost=0.06)
    steps.run_all(stage.job, "january")
    assert stage.job.budget.status()["spent_usd"] < 0.20
    assert stage.job.budget.under_cap()


# --- 4. a roll back sticks -------------------------------------------------------------------------------

def test_a_rolled_back_promotion_is_not_made_again(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    was = stage.library.live().version
    stage.library.roll_back(was - 1, by="owner", day="2027-04-01", why="not for everybody yet")
    before = live(stage)
    for run in ("april", "may"):
        ask_and_explain(stage, GERMANS)
        steps.run_all(stage.job, run)
        stage.now[0] += MONTH
    assert live(stage) == before == [("umsatz", "Germany", "trial", 50)]


def everywhere_ready(stage) -> None:
    release(stage, *(LearnedName(word="umsatz", typed="umsatz", target=SALES, country=c, stage="country",
                                 people=6, since="2026-01-01", item="umsatz") for c in ("Germany", "France")))
    for country, first in (("Germany", 0), ("France", 6)):
        people = [f"e{n}" for n in range(first, first + 6)]
        for person in people:
            say(stage, person, UMSATZ | {"id": country}, f"What was umsatz in {country} in 2013?")


def test_a_rolled_back_everywhere_is_not_made_again(tmp_path):
    stage = small_stage(tmp_path)
    everywhere_ready(stage)
    steps.run_all(stage.job, "a")
    assert ("umsatz", None, "everywhere", 100) in live(stage)
    stage.library.roll_back(1, by="owner", day="2027-01-02", why="not in every country")
    steps.run_all(stage.job, "b")
    assert [row[1] for row in live(stage)] == ["France", "Germany"]


def test_a_word_held_in_one_country_does_not_come_back_through_everywhere(tmp_path):
    stage = small_stage(tmp_path)
    everywhere_ready(stage)
    names = stage.library.live().names
    canada = names[0].model_copy(update={"country": "Canada"})
    release(stage, *names, canada)
    stage.library.take_back("umsatz", "Canada", by="owner", day="2027-01-02", why="wrong there")
    steps.run_all(stage.job, "a")
    assert ("umsatz", None, "everywhere", 100) not in live(stage)


# --- 5. the owner's no is kept ---------------------------------------------------------------------------

def test_a_refused_word_stays_refused_in_every_spelling(tmp_path):
    stage = small_stage(tmp_path)
    stage.library.refuse("um-satz", "Germany", day="2027-01-02", why="not ours")
    ask_and_explain(stage, GERMANS)
    steps.run_all(stage.job, "january")
    assert live(stage) == [] and stage.job.drafter.calls == 0


def test_refusing_a_live_word_takes_every_spelling_of_it_back(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, *(LearnedName(word=word, typed=typed, target=SALES, country="Germany", stage="country",
                                 people=6, since="2027-01-01", item="e tail")
                     for word, typed in (("e tail", "e-tail"), ("etail", "etail"))))
    stage.library.refuse("etail", None, day="2027-01-02", why="no")
    assert live(stage) == []


def test_deleting_the_owners_file_is_no_new_evidence(tmp_path):
    stage = small_stage(tmp_path, drafter=SuspectsOneWord({"words": [UMSATZ]}, honest=False))
    word = UMSATZ | {"word": "absatz"}
    ask_and_explain(stage, GERMANS, ask=german("absatz"), word=word)
    steps.run_all(stage.job, "january")
    (paper,) = stage.job.blobs.keys("owner/")
    (stage.job.blobs.root / paper).unlink()
    stage.job.drafter = ScriptedDrafter({"words": []}, honest=False)       # today the model says yes
    steps.run_all(stage.job, "february")
    assert live(stage) == []
    ask_and_explain(stage, [f"n{n}" for n in range(4)], ask=german("absatz"), word=word)
    steps.run_all(stage.job, "march")                                      # four more people: look again
    assert [row[0] for row in live(stage)] == ["absatz"]


def test_an_owners_file_covers_the_words_other_spellings(tmp_path):
    stage = small_stage(tmp_path, drafter=ScriptedDrafter({"words": []}, honest=False))
    stage.job.blobs.put("owner/nopat.germany.yaml", b"with the owner", "application/yaml")
    ask_and_explain(stage, GERMANS, ask=german("no-pat"), then=MARGIN_ASK)
    steps.run_all(stage.job, "january")
    assert live(stage) == []


# --- 6. an objection names another meaning ---------------------------------------------------------------

def test_a_no_about_something_else_takes_nothing_back(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    for person in GERMANS[:4]:
        say(stage, person, UMSATZ, ASK)
        say(stage, person, UMSATZ, "No discount this time, what was umsatz in Germany in 2012?")
        say(stage, person, UMSATZ, "no, that is wrong")
    stage.now[0] += 1
    steps.run_all(stage.job, "later")
    assert [row[0] for row in live(stage)] == ["umsatz"]


def test_one_person_cannot_take_a_word_from_everybody(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    stage.now[0] += 100 * 86400                                 # every earlier record has expired
    say(stage, "n1", UMSATZ, ASK)
    say(stage, "n1", UMSATZ, f"No, I meant {MARGIN_ASK}")
    steps.run_all(stage.job, "later")
    assert [row[0] for row in live(stage)] == ["umsatz"]


def test_a_word_taken_back_leaves_the_owner_a_file(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    for person in GERMANS[:3]:
        say(stage, person, UMSATZ, ASK)
        say(stage, person, UMSATZ, f"No, I meant {MARGIN_ASK}")
    steps.run_all(stage.job, "later")
    assert live(stage) == []
    paper = stage.job.blobs.get("owner/umsatz.germany.yaml").decode()
    assert "taken back" in paper and "gross margin" in paper.lower()


# --- 7. everywhere means different people in more than one country ----------------------------------------

def test_a_word_without_a_country_never_skips_the_countries(tmp_path):
    stage = small_stage(tmp_path)
    for month in range(5):
        ask_and_explain(stage, GERMANS, "What was umsatz in 2013?", "What were total sales in 2013?")
        steps.run_all(stage.job, f"m{month}")
        stage.now[0] += MONTH
    assert {row[2] for row in live(stage)} == {"trial"}
    answers = [say(stage, person, UMSATZ | {"id": "c"}, "What was umsatz in Canada in 2013?")
               for person in GERMANS]
    assert not any(turn.answer.learned for turn in answers)         # nor is it used for a country


def test_the_same_people_in_two_countries_count_once(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, *(LearnedName(word="umsatz", typed="umsatz", target=SALES, country=c, stage="country",
                                 people=8, since="2026-01-01", item="umsatz") for c in ("Germany", "France")))
    for country in ("Germany", "France"):
        for person in GERMANS:
            say(stage, person, UMSATZ | {"id": country}, f"What was umsatz in {country} in 2013?")
    steps.run_all(stage.job, "a")                                   # 8 people twice are not 16
    assert ("umsatz", None, "everywhere", 100) not in live(stage)


# --- 8. words nobody explains take no slot ----------------------------------------------------------------

def test_unexplained_and_barely_explained_words_do_not_fill_the_run(tmp_path):
    stage = small_stage(tmp_path)
    settings = stage.job.policy.settings.model_copy(update={"max_words": 1})
    stage.job.policy = stage.job.policy.model_copy(update={"settings": settings})
    ask_and_explain(stage, GERMANS[:6])
    for junk in ("zorp", "blib"):
        for person in range(9):
            say(stage, f"s{person}", UMSATZ | {"id": junk}, german(junk))
        ask_and_explain(stage, ["s1", "s2", "s3"], ask=german(junk), word=UMSATZ | {"id": junk})
    steps.run_all(stage.job, "january")
    assert [row[0] for row in live(stage)] == ["umsatz"]


# --- 9. a trial does not widen because time has passed -----------------------------------------------------

def test_a_trial_nobody_uses_stays_as_small_as_it_was(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    steps.run_all(stage.job, "january")
    for month in ("february", "march"):
        stage.now[0] += 20 * 86400
        steps.run_all(stage.job, month)
    assert live(stage) == [("umsatz", "Germany", "trial", 25)]


# --- 10. taking back twice ----------------------------------------------------------------------------------

def test_a_second_take_back_works_like_the_first(tmp_path):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    first = stage.library.live().version
    stage.library.take_back("umsatz", "Germany", by="owner", day="2027-05-01", why="wrong")
    stage.library.roll_back(first, by="owner", day="2027-05-02", why="right after all")
    number = stage.library.take_back("umsatz", "Germany", by="owner", day="2027-05-03", why="wrong again")
    assert live(stage) == [] and stage.library.live().version == number


# --- 11. a question about a document stays one --------------------------------------------------------

@pytest.mark.parametrize("question", [
    "What does the price list say about umsatz in Germany?",
    "Which document explains how umsatz is booked in Germany?",
])
def test_a_document_question_is_not_turned_into_a_sales_question(tmp_path, question):
    stage = small_stage(tmp_path)
    learn_umsatz(stage)
    reading = stage.learner.names_for(None).read(question, stage.job.vocabulary)
    assert (reading.question, reading.used, reading.choice) == (question, (), None)
    assert ask_public(stage, ASK).learned                           # an ordinary question still gets it


def test_the_test_step_asks_document_questions_with_the_new_word(tmp_path, monkeypatch):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    monkeypatch.setattr(steps.regression.reading, "_fully_read", lambda *args: True)   # the guard is gone
    assert steps.run_all(stage.job, "january")["released"] is False
    assert "document question" in report(stage, "january")["refused"]["umsatz.germany"]


# --- 13. the key is read late, and its loss costs nothing but lessons ---------------------------------

def test_a_key_that_cannot_be_read_stops_no_answer(tmp_path, monkeypatch):
    from session_helpers import AW

    from agentic_reporting.learning import learner

    def away(name):
        raise ConnectionError("Secrets Manager is away")
    monkeypatch.setenv("LEARNING_ENABLED", "1")
    monkeypatch.setenv("LEARNING_STORE", (tmp_path / "learning").as_uri())
    monkeypatch.setenv("LEARNING_PERSON_KEY_ID", "arn:invented")
    monkeypatch.setattr(learner.secret_store, "read", away)
    stage = small_stage(tmp_path / "stage")
    stage.deps.learner = learner.learner_from_env(AW, lambda: stage.deps.store)
    ask_and_explain(stage, GERMANS[:2])
    assert say(stage, "g7", UMSATZ, KNOWN).status == "answered"
    assert records(stage) == []


# --- 14. a word the test refuses goes to the owner, once ----------------------------------------------

def test_a_word_refused_by_the_test_gets_a_file_and_is_not_paid_for_again(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    stage.job.questions = (ASK,)                                    # a test question that holds the word
    steps.run_all(stage.job, "january")
    assert ASK in stage.job.blobs.get("owner/umsatz.germany.yaml").decode()
    (Path(stage.job.blobs.root) / "owner/umsatz.germany.yaml").unlink()
    ask_and_explain(stage, GERMANS)
    steps.run_all(stage.job, "february")
    assert stage.job.drafter.calls == 1 and live(stage) == []


# --- minor --------------------------------------------------------------------------------------------

def test_words_joined_by_a_tab_or_a_slash_are_not_one_word(tmp_path):
    stage = small_stage(tmp_path)
    release(stage, LearnedName(word="sell in", typed="sell-in", target="metric:reseller_sales",
                               country="Germany", stage="country", people=6, since="2027-01-01"))
    names = stage.learner.names_for(None)
    for between in (" ", "\t", "/", ", "):
        question = f"What did we sell{between}in Germany in 2013?"
        assert names.read(question, stage.job.vocabulary).used == ()


def test_a_forget_that_fails_does_not_say_done(tmp_path, monkeypatch):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS[:1])
    say(stage, GERMANS[0], UMSATZ, "forget everything")

    def broken(*args):
        raise ConnectionError("away")
    monkeypatch.setattr(stage.learner.signals, "forget", broken)
    told = say(stage, GERMANS[0], UMSATZ, "yes").answer
    assert not told.text.startswith("Done") and "again" in told.text
