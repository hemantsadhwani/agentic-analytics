"""The five steps: repeated, cut off halfway, out of order, over the cap; released once (ADR-0046)."""

from __future__ import annotations

import json

import pytest
from learning_helpers import (
    GERMANS,
    UMSATZ,
    CountingDrafter,
    ask_and_explain,
    run_with_yes,
    say_yes_to_all,
    small_stage,
)
from session_helpers import needs_aw

from agentic_reporting.blobs import LocalBlobs
from agentic_reporting.day_budget import MemoryBudget
from agentic_reporting.learning import steps, testing
from agentic_reporting.learning.handler import handler
from agentic_reporting.learning.library import Library, Superseded
from eval.learning_crowd import say

pytestmark = needs_aw


class DiesAt(LocalBlobs):
    """A store that fails once, at the write with this number: the function is stopped there."""

    def __init__(self, root, write: int) -> None:
        super().__init__(root)
        self.left = write

    def _write(self, write, args, before: bool):
        self.left -= 1
        if self.left == 0 and before:
            raise ConnectionError("stopped before the write")
        done = write(*args)
        if self.left == 0:
            raise ConnectionError("stopped after the write")
        return done

    before = True

    def put(self, *args):
        return self._write(super().put, args, self.before)

    def put_new(self, *args):
        return self._write(super().put_new, args, self.before)

    def replace(self, *args):
        return self._write(super().replace, args, self.before)


@pytest.fixture
def stage(tmp_path):
    stage = small_stage(tmp_path)
    ask_and_explain(stage, GERMANS)
    return stage


@pytest.fixture
def approved(stage):
    """January's run asked a person about "umsatz", and the person said yes."""
    steps.run_all(stage.job, "january")
    assert say_yes_to_all(stage) == ["umsatz"]
    return stage


def names(job) -> list[tuple]:
    return [(n.word, n.target, n.country, n.stage, n.percent) for n in job.library.live().names]


WANTED = [("umsatz", "metric:total_sales", "Germany", "trial", 25)]


def waiting(job) -> list[tuple]:
    return [(word.typed, word.target, word.country) for word in job.library.waiting()]


ASKED = [("umsatz", "metric:total_sales", "Germany")]


def test_a_new_word_waits_for_a_person_and_nobody_gets_it(stage):
    state = steps.run_all(stage.job, "january")
    assert state == {"run": "january", "version": 0, "released": False}
    assert steps.run_all(stage.job, "january") == state
    assert (names(stage.job), stage.job.library.numbers(), waiting(stage.job)) == ([], [0], ASKED)
    for month in ("february", "march"):                         # silence is not a yes
        stage.now[0] += 20 * 86400
        ask_and_explain(stage, GERMANS)
        assert steps.run_all(stage.job, month)["released"] is False
    assert (names(stage.job), waiting(stage.job), stage.job.drafter.calls) == ([], ASKED, 1)


def test_a_yes_starts_the_trial_in_the_next_run_and_a_second_try_changes_nothing(approved):
    assert names(approved.job) == []                            # the yes itself releases nothing
    state = steps.run_all(approved.job, "february")
    assert state == {"run": "february", "version": 1, "released": True}
    assert steps.run_all(approved.job, "february") == state
    assert (names(approved.job), approved.job.library.numbers()) == (WANTED, [0, 1])
    assert approved.job.drafter.calls == 1                      # no second draft can undo the yes
    assert b"umsatz" in approved.job.blobs.get("git/learned_names.yaml")


def test_a_word_with_a_yes_is_tested_again(approved):
    approved.job.questions = ("What was umsatz in Germany in 2013?",)
    assert steps.run_all(approved.job, "february")["released"] is False
    assert "test question" in approved.job.blobs.get("owner/umsatz.germany.yaml").decode()


def test_a_word_people_no_longer_agree_about_gets_no_trial_despite_the_yes(approved):
    margin = "What was total gross margin in Germany in 2013?"
    ask_and_explain(approved, [f"m{n}" for n in range(6)], then=margin)
    assert steps.run_all(approved.job, "february")["released"] is False
    assert "people disagree" in approved.job.blobs.get("owner/umsatz.germany.yaml").decode()


def cut_off(stage, folder, write: int, before: bool, run: str) -> dict:
    """The run with its store failing once at this write; Step Functions tries again."""
    stage.job.blobs = DiesAt(folder, write)
    stage.job.blobs.before = before
    for _ in range(3):
        try:
            state = steps.run_all(stage.job, run)
            break
        except ConnectionError:
            continue
    assert stage.job.blobs.left <= 0, "this run has fewer writes: the test did not cut it"
    return state


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("write", range(1, 7))
def test_a_run_that_asks_a_person_cut_off_at_any_write_ends_the_same(stage, tmp_path, write, before):
    state = cut_off(stage, tmp_path / "other", write, before, "january")
    assert state == {"run": "january", "version": 0, "released": False}
    assert (names(stage.job), stage.job.library.numbers(), waiting(stage.job)) == ([], [0], ASKED)


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("write", range(1, 8))
def test_a_run_that_releases_cut_off_at_any_write_ends_the_same(approved, write, before):
    state = cut_off(approved, approved.job.blobs.root, write, before, "february")
    assert state == {"run": "february", "version": 1, "released": True}
    assert (names(approved.job), approved.job.library.numbers()) == (WANTED, [0, 1])


class NoRightToTheYeses(LocalBlobs):
    """What the job may write on AWS: everything but the file with the yeses (learning.tf)."""

    def put(self, key, *args):
        assert key != "yeses.json", "the job writes a yes"
        return super().put(key, *args)

    def put_new(self, key, *args):
        assert key != "yeses.json", "the job writes a yes"
        return super().put_new(key, *args)

    def replace(self, key, *args):
        assert key != "yeses.json", "the job writes a yes"
        return super().replace(key, *args)


def test_no_step_of_the_job_ever_writes_a_yes(stage):
    """Five runs: a word waits, a trial, a wider trial, a whole country, and its users take it back."""
    own, limited = stage.job.blobs, NoRightToTheYeses(stage.job.blobs.root)
    for month in range(5):
        ask_and_explain(stage, GERMANS)
        if month == 4:
            for person in GERMANS[:4]:
                say(stage, person, UMSATZ, "No, I meant total gross margin in Germany in 2013")
        stage.job.blobs = limited
        steps.run_all(stage.job, f"month-{month}")
        stage.job.blobs = own
        say_yes_to_all(stage)
        stage.now[0] += 20 * 86400
    assert len(stage.job.library.numbers()) == 5 and names(stage.job) == []
    assert not stage.job.library.for_a_person


def test_two_runs_at_once_release_one_version(approved):
    for step in ("group", "propose", "route", "test"):
        steps.run_step(approved.job, step, "first")
        steps.run_step(approved.job, step, "second")
    steps.run_step(approved.job, "release", "first")
    with pytest.raises(Superseded):
        steps.run_step(approved.job, "release", "second")
    assert approved.job.library.numbers() == [0, 1]


def test_a_no_during_a_run_wins(approved):
    for step in ("group", "propose", "route", "test"):
        steps.run_step(approved.job, step, "february")
    approved.job.library.refuse("umsatz", "Germany", day="2027-02-01", why="no")
    steps.run_step(approved.job, "release", "february")
    assert names(approved.job) == [] and waiting(approved.job) == []


def test_a_roll_back_during_a_run_wins(stage):
    run_with_yes(stage, "january")
    stage.now[0] += 86400
    ask_and_explain(stage, GERMANS)
    assert steps.run_step(stage.job, "group", "february")["moves"] == 1
    stage.job.library.roll_back(0, by="owner", day="2027-02-01", why="wrong")
    for step in ("propose", "route", "test"):
        steps.run_step(stage.job, step, "february")
    with pytest.raises(Superseded):
        steps.run_step(stage.job, "release", "february")
    assert stage.job.library.live().names == ()
    assert steps.run_all(stage.job, "march")["released"] is False      # a held word stays out


def test_a_word_that_changes_a_test_question_is_refused(stage):
    stage.job.questions = ("What was umsatz in Germany in 2013?",)
    assert steps.run_all(stage.job, "january")["released"] is False
    assert waiting(stage.job) == []                             # nobody is asked about a word that failed
    report = json.loads(stage.job.blobs.get("runs/january/report.json"))
    assert "changes how this test question is read" in report["refused"]["umsatz.germany"]


def test_a_clashing_word_does_not_hold_back_the_others(tmp_path):
    """The proof run of 27 Dec 2026: one word's clash was blamed on all ten, so none was released."""
    helmets = {"id": "w2", "word": "casques", "country": "France", "true": True, "people": GERMANS}
    stage = small_stage(tmp_path, UMSATZ, helmets)
    ask_and_explain(stage, GERMANS)
    ask_and_explain(stage, GERMANS, "What were total sales of casques in France in 2013?",
                    "What were total sales of Helmets in France in 2013?", helmets)
    # this question names no country: with "umsatz" known in one country only, the product would ask back
    stage.job.questions = ("What was umsatz in 2013?",)
    assert run_with_yes(stage, "january")["released"] is True
    assert [n.word for n in stage.job.library.live().names] == ["casque"]
    assert list(json.loads(stage.job.blobs.get("runs/january/report.json"))["refused"]) == ["umsatz.germany"]


def test_a_changed_answer_of_the_real_model_refuses_the_new_words(stage, monkeypatch):
    def replies(question, *args):
        return ["answered", [[2 if "umsatz" in question else 1]]], 0.001
    monkeypatch.setattr(testing.paid, "ask_for_rows", replies)
    stage.job.asker = object()
    assert run_with_yes(stage, "january")["released"] is False
    assert stage.job.library.numbers() == [0] and waiting(stage.job) == []


def test_the_cap_stops_the_drafts_and_the_word_waits(stage):
    stage.job.budget = MemoryBudget(10, 0.0)                    # the shared dollar cap is reached
    assert steps.run_all(stage.job, "january")["released"] is False
    assert stage.job.drafter.calls == 0
    report = json.loads(stage.job.blobs.get("runs/january/report.json"))
    assert report["decisions"]["umsatz.germany"]["route"] == "wait"
    stage.job.budget = None
    assert run_with_yes(stage, "february")["released"] is True         # nothing was lost


def test_one_person_and_a_crowd_of_visitors_never_make_an_item(tmp_path):
    stage = small_stage(tmp_path)
    for _ in range(20):
        ask_and_explain(stage, GERMANS[:1])
    assert steps.run_all(stage.job, "january")["released"] is False
    assert json.loads(stage.job.blobs.get("runs/january/group.json"))["items"] == []
    assert stage.job.drafter.calls == 0                         # a word of one person goes to no model


def test_a_doubtful_word_becomes_the_owners_file_once(tmp_path):
    word = UMSATZ | {"word": "takings-less-postage"}
    drafter = CountingDrafter({"words": [word]}, honest=False)
    stage = small_stage(tmp_path, word, drafter=drafter)
    ask_and_explain(stage, GERMANS, ask="What was takings-less-postage in Germany in 2013?", word=word)
    steps.run_all(stage.job, "january")
    (key,) = stage.job.blobs.keys("owner/")
    paper = stage.job.blobs.get(key).decode()
    assert "how a number is worked out" in paper and "add_synonyms" not in paper
    assert not any(person in paper for person in GERMANS)
    stage.job.blobs.put(key, b"the owner is writing here", "application/yaml")
    steps.run_all(stage.job, "february")
    assert stage.job.blobs.get(key) == b"the owner is writing here"
    assert drafter.calls == 0 and stage.job.library.numbers() == [0]


# --- the function in the cloud ------------------------------------------------------------------------

def test_the_function_runs_one_step_and_names_its_errors(stage, capsys):
    assert handler({"step": "group", "run": "january"}, job=stage.job)["items"] == 1
    line = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (line["event"], line["step"], line["status"]) == ("learning", "group", "ok")
    for event in ({"step": "publish", "run": "january"}, {"step": "group", "run": "../x"},
                  {"step": "release", "run": "january"}):       # unknown, a bad name, out of order
        with pytest.raises(steps.Rejected):
            handler(event, job=stage.job)


def test_the_deploy_check_loads_everything_and_reads_every_question():
    checked = handler({"check": "imports"})
    assert checked["ok"] and checked["test_questions"] > 100


def test_library_reads_what_the_job_wrote(stage):
    run_with_yes(stage, "january")
    assert [n.word for n in Library(stage.job.blobs).live().names] == ["umsatz"]
