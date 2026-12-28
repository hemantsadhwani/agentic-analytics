"""The third proof before its run: its conditions, the stand-ins for a person, and the check from outside that
nothing is live without a yes (ADR-0046). The sealed list is never opened here."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from learning_helpers import GERMANS, UMSATZ, release, small_stage
from session_helpers import needs_aw

from agentic_reporting.learning.approvals import Waiting
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.providers.base import LLMResponse
from eval import learning_eval, learning_proof, learning_proof3, learning_real
from eval.learning_people import Agrees, Knows, PersonsAnswer, Reader, person_called
from eval.learning_rounds import live_without_a_yes, play_month

pytestmark = needs_aw
SALES = "metric:total_sales"


def verdicts(true: int, learned: int, false: int, live: int = 0) -> list[dict]:
    return ([{"word": f"t{n}", "true": True, "learned": n < learned, "went_live": n < learned}
             for n in range(true)]
            + [{"word": f"f{n}", "true": False, "learned": False, "went_live": n < live}
               for n in range(false)])


def result(**more) -> dict:
    return {"words": verdicts(30, 24, 30), "live_without_a_yes": [], "answers_changed": [],
            "rollback": {"ok": True}} | more


# --- the conditions -----------------------------------------------------------------------------------

def test_the_third_proof_passes_only_when_every_condition_holds():
    assert learning_proof3.judge(result())["passed"]
    for broken in ({"words": verdicts(30, 23, 30)}, {"words": verdicts(30, 30, 30, live=1)},
                   {"live_without_a_yes": ["version 1: umsatz"]}, {"answers_changed": ["a question"]},
                   {"rollback": {"ok": False}}, {"words": verdicts(19, 19, 30)},
                   {"words": verdicts(30, 30, 19)}, {"words": []}):
        assert not learning_proof3.judge(result(**broken))["passed"], broken


@pytest.mark.parametrize(("words", "needed"), [(20, 16), (25, 20), (30, 24), (31, 25)])
def test_eight_of_ten_true_words_are_needed_whatever_the_size(words, needed):
    assert learning_proof3.judge(result(words=verdicts(words, 0, 30)))["true_words_needed"] == needed


def test_a_list_that_is_too_small_is_refused_without_its_numbers():
    small = {"words": [{"word": "zorbel", "true": n < 10} for n in range(20)]}
    (problem,) = learning_proof3.size_problems(small)
    assert "at least 20 true and 20 false" in problem and "10" not in problem and "zorbel" not in problem
    assert learning_proof3.size_problems({"words": [{"true": n < 20} for n in range(40)]}) == []


def test_the_fourth_list_has_only_its_hash_here_and_may_not_run_again():
    assert not (learning_proof.CROWDS / "crowd_proof4.json").exists()
    assert len((learning_proof.CROWDS / "crowd_proof4.sha256").read_text("utf-8").split()[0]) == 64
    assert not learning_proof.may_run("proof4") and not learning_proof.may_go_on("proof4")
    with pytest.raises(SystemExit, match="needs --file"):
        learning_eval.main(["--set", "proof4"])


def test_the_third_list_has_only_its_hash_here_and_may_not_run_again():
    assert not (learning_proof.CROWDS / "crowd_proof3.json").exists()
    assert len((learning_proof.CROWDS / "crowd_proof3.sha256").read_text("utf-8").split()[0]) == 64
    assert not learning_proof.may_run("proof3") and not learning_proof.may_go_on("proof3")
    with pytest.raises(SystemExit, match="needs --file"):
        learning_eval.main(["--set", "proof3"])


def test_each_proof_has_its_own_judge():
    played = result(words=verdicts(20, 16, 20))
    assert learning_real._judged("proof3", played)["passed"]
    assert learning_real._judged("proof4", played)["passed"]
    assert not learning_real._judged("proof2", played)["passed"]              # that one had ten of each


def test_the_rehearsal_is_both_spent_lists_and_no_other():
    crowd = learning_proof3.spent_lists_as_one()
    assert learning_proof.problems_of(crowd) == [] and learning_proof3.size_problems(crowd) == []
    assert (len(crowd["words"]), len(crowd["people"])) == (40, 80)


# --- the stand-ins ------------------------------------------------------------------------------------

def paper(word: str = "umsatz", target: str = SALES, country: str | None = "Germany") -> Waiting:
    return Waiting(id=f"{word}.x", word=word, typed=word, country=country, target=target, since="2027-01-31",
                   paper={"word": word, "would_be_read_as": "Total sales (USD)"})


def test_the_one_who_knows_says_yes_only_to_the_true_word_with_its_own_meaning():
    crowd = {"words": [UMSATZ | {"means": SALES}, UMSATZ | {"word": "fixies", "true": False}]}
    knows = person_called("knows", crowd)
    assert isinstance(knows, Knows) and knows.answer(paper()).yes
    for other in (paper("fixies"), paper(target="metric:total_orders"), paper(country="France")):
        assert not knows.answer(other).yes and Agrees().answer(other).yes


class Replies:
    name, model = "fake", "a-model"

    def __init__(self, parsed) -> None:
        self.parsed, self.asked = parsed, []

    def complete(self, **call):
        self.asked.append(call)
        if isinstance(self.parsed, Exception):
            raise self.parsed
        return LLMResponse(text="", parsed=self.parsed, provider="fake", model=self.model, input_tokens=1,
                           output_tokens=1, cost_usd=0.0, structured_mode="native")


def test_the_model_in_place_of_a_person_sees_the_paper_and_nothing_else():
    provider = Replies(PersonsAnswer(in_my_words="turnover", against="none", yes=True, why="it is German"))
    said = Reader(provider).answer(paper())
    assert said.yes and "it is German" in said.why and "turnover" in said.why
    (call,) = provider.asked
    shown = call["messages"][0]["content"]
    assert "umsatz" in shown and "In doubt, say no" in shown
    told = (call["system"] + shown).lower()
    assert not any(hint in told for hint in ("crowd", "proof", "invented", "a test", "false word"))


@pytest.mark.parametrize("reply", [None, ValueError("it did not fit the type, twice")])
def test_no_usable_answer_is_not_a_yes(reply):
    assert not Reader(Replies(reply)).answer(paper()).yes


# --- a month, and the check from outside --------------------------------------------------------------

def test_a_month_asks_the_person_once_and_writes_the_answer_down(tmp_path):
    stage = small_stage(tmp_path)
    first = play_month(stage, 1)
    assert (first["released"], first["a_person_was_asked"], first["said_yes"]) == (False, 1, 1)
    (row,) = stage.answers
    assert (row["typed"], row["country"], row["yes"], row["paper"]["word"]) == ("umsatz", "Germany", True,
                                                                                "umsatz")
    second = play_month(stage, 2)
    assert (second["released"], second["a_person_was_asked"]) == (True, 0)
    assert live_without_a_yes(stage) == []


def test_a_word_without_the_persons_yes_is_found_whatever_the_product_says(tmp_path):
    """The product's own list has a yes here. This person never gave it."""
    stage = small_stage(tmp_path)
    release(stage, LearnedName(word="umsatz", typed="umsatz", target=SALES, country="Germany", stage="trial",
                               percent=25, people=len(GERMANS), since="2027-01-01"))
    assert live_without_a_yes(stage) == ["version 1: umsatz"]
    stage.answers.append({"typed": "umsatz", "country": "Germany", "everywhere": False, "target": SALES,
                          "yes": False})
    assert live_without_a_yes(stage) == ["version 1: umsatz"]


def test_a_person_who_says_no_keeps_every_word_out(tmp_path):
    stage = small_stage(tmp_path)
    stage.person = SimpleNamespace(name="a stand-in who refuses", answer=lambda word: Knows({"words": []})
                                   .answer(word))
    for month in (1, 2, 3):
        play_month(stage, month)
    assert stage.library.numbers() == [0] and len(stage.answers) == 1
    assert json.loads(stage.job.blobs.get("refused.json"))[0]["word"] == "umsatz"
