"""The five steps: repeated, cut off halfway, out of order, over the cap; released once (ADR-0046)."""

from __future__ import annotations

import json

import pytest
from learning_helpers import GERMANS, UMSATZ, CountingDrafter, ask_and_explain, small_stage
from session_helpers import needs_aw

from agentic_reporting.blobs import LocalBlobs
from agentic_reporting.day_budget import MemoryBudget
from agentic_reporting.learning import steps, testing
from agentic_reporting.learning.handler import handler
from agentic_reporting.learning.library import Library, Superseded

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


def names(job) -> list[tuple]:
    return [(n.word, n.target, n.country, n.stage, n.percent) for n in job.library.live().names]


WANTED = [("umsatz", "metric:total_sales", "Germany", "trial", 25)]


def test_a_run_releases_a_trial_and_a_second_try_changes_nothing(stage):
    state = steps.run_all(stage.job, "january")
    assert state == {"run": "january", "version": 1, "released": True}
    assert steps.run_all(stage.job, "january") == state
    assert (names(stage.job), stage.job.library.numbers(), stage.job.drafter.calls) == (WANTED, [0, 1], 1)
    assert b"umsatz" in stage.job.blobs.get("git/learned_names.yaml")


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("write", range(1, 9))
def test_a_run_cut_off_at_any_write_ends_the_same(stage, tmp_path, write, before):
    stage.job.blobs = DiesAt(tmp_path / "other", write)
    stage.job.blobs.before = before
    for _ in range(3):                                          # Step Functions tries again
        try:
            state = steps.run_all(stage.job, "january")
            break
        except ConnectionError:
            continue
    assert stage.job.blobs.left <= 0, "this run has fewer writes: the test did not cut it"
    assert state == {"run": "january", "version": 1, "released": True}
    assert (names(stage.job), stage.job.library.numbers()) == (WANTED, [0, 1])


def test_two_runs_at_once_release_one_version(stage):
    for step in ("group", "propose", "route", "test"):
        steps.run_step(stage.job, step, "first")
        steps.run_step(stage.job, step, "second")
    steps.run_step(stage.job, "release", "first")
    with pytest.raises(Superseded):
        steps.run_step(stage.job, "release", "second")
    assert stage.job.library.numbers() == [0, 1]


def test_a_roll_back_during_a_run_wins(stage):
    steps.run_all(stage.job, "january")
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
    assert steps.run_all(stage.job, "january")["released"] is True
    assert [n.word for n in stage.job.library.live().names] == ["casque"]
    assert list(json.loads(stage.job.blobs.get("runs/january/report.json"))["refused"]) == ["umsatz.germany"]


def test_a_changed_answer_of_the_real_model_refuses_the_new_words(stage, monkeypatch):
    def replies(question, *args):
        return ["answered", [[2 if "umsatz" in question else 1]]], 0.001
    monkeypatch.setattr(testing.paid, "ask_for_rows", replies)
    stage.job.asker = object()
    assert steps.run_all(stage.job, "january")["released"] is False
    assert stage.job.library.numbers() == [0]


def test_the_cap_stops_the_drafts_and_the_word_waits(stage):
    stage.job.budget = MemoryBudget(10, 0.0)                    # the shared dollar cap is reached
    assert steps.run_all(stage.job, "january")["released"] is False
    assert stage.job.drafter.calls == 0
    report = json.loads(stage.job.blobs.get("runs/january/report.json"))
    assert report["decisions"]["umsatz.germany"]["route"] == "wait"
    stage.job.budget = None
    assert steps.run_all(stage.job, "february")["released"] is True    # nothing was lost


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
    steps.run_all(stage.job, "january")
    assert [n.word for n in Library(stage.job.blobs).live().names] == ["umsatz"]
