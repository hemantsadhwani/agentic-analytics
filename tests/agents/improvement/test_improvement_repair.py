"""Steps 4 to 7: a test that fails today, a gate that refuses a loss, a hidden set that only the gate sees."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from improvement_helpers import DB, GROUP, a_diagnosis, says, the_fault

from agentic_reporting.agents.improvement import note
from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA
from agentic_reporting.agents.improvement.cases import KNOWN, Checks, read_cases
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.fix import FixReply, apply_edits, write_fix
from agentic_reporting.agents.improvement.gate import Gate, Measured
from agentic_reporting.agents.improvement.records import Diagnosis, Edit
from agentic_reporting.agents.improvement.repair import Workshop, repair
from agentic_reporting.agents.improvement.run_cases import Outcome, Runner
from agentic_reporting.agents.improvement.write_test import Bench, NewTest, write_test
from eval.improvement_faults import plant, scratch_copy

METRICS = "specs/metrics.yaml"
FAULT = the_fault("metric-units-formula")
GOOD_TEST = NewTest(like="words-sales", input="How many units did we sell in France?",
                    checks=Checks(has=("SUM(FactSales.OrderQuantity)",)), why="Units are a sum.")
GOOD_FIX = FixReply(edits=[Edit(find=FAULT.put, replace=FAULT.find)], why="It sums the quantity again.")
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="run python samples/load_adventureworks.py")

OPENED: list[str] = []          # every file that Python opens while the watch is on
WATCH = {"on": False}


def _watch(event: str, args: tuple) -> None:
    if event == "open" and WATCH["on"]:
        OPENED.append(str(args[0]))


sys.addaudithook(_watch)        # it cannot be taken away again, so it has a switch


@pytest.fixture
def root() -> Iterator[Path]:
    """A copy of the prompts, specs and case sets with one fault planted."""
    with scratch_copy() as folder:
        plant(FAULT, folder)
        yield folder


def diagnosis(root: Path, **changes: Any) -> Diagnosis:
    group = {**GROUP, "agent": "sales_chat", "signal": "correction", "reason": None, "prompt": None}
    return a_diagnosis(**{"group": group, "fault": "spec_wrong", "file": METRICS,
                          "file_hash": Desk(root).hash(METRICS), **changes})


def shop(root: Path, *replies: Any) -> Workshop:
    """The writing model follows ``replies``; the agents' model fails every case that would call it."""
    return Workshop(root, DB, {GEMMA: Broken(), DEEPSEEK: Both(says(*replies))})


class Broken:
    """A model whose replies pass no check: before a fix and after it alike."""

    name, model = "fake", "broken"

    def complete(self, *, schema: Any, **_: Any) -> Any:
        return schema.model_validate("not a reply")


class Both:
    """The writing model for the team's own two reply types, and a broken one for the eval cases."""

    name, model = "fake", "both"

    def __init__(self, writer: Any) -> None:
        self.writer = writer

    def complete(self, *, schema: Any, **call: Any) -> Any:
        model = self.writer if schema in (NewTest, FixReply) else Broken()
        return model.complete(schema=schema, **call)


def bench(root: Path) -> Bench:
    return Bench(Runner(root, DB, {}))


# --- the failing test ---------------------------------------------------------------------------

def test_a_new_test_must_fail_today(root: Path) -> None:
    passes_today = GOOD_TEST.model_copy(update={"checks": Checks(has=("metric: total_units",))})
    model = says(passes_today, GOOD_TEST)
    test = write_test(diagnosis(root), bench(root), model)
    assert test.fails_today == ("it lacks: SUM(FactSales.OrderQuantity)",)
    assert "passes today" in model.calls[1]["messages"][0]["content"]


def test_without_a_failing_test_there_is_no_fix(root: Path) -> None:
    passes_today = GOOD_TEST.model_copy(update={"checks": Checks(has=("metric: total_units",))})
    before = Desk(root).read(METRICS)
    done = repair(diagnosis(root), shop(root, passes_today, passes_today, passes_today))
    assert (done.outcome, done.why, done.fix) == ("dropped", "no test could show the fault", None)
    assert Desk(root).read(METRICS) == before


# --- the fix ------------------------------------------------------------------------------------

def test_an_edit_must_find_its_text_exactly_once() -> None:
    assert apply_edits("a b c", [Edit(find="b", replace="x")]) == "a x c"
    for text in ("a c", "b b"):
        with pytest.raises(ValueError, match="exactly once"):
            apply_edits(text, [Edit(find="b", replace="x")])


def test_a_change_that_does_not_help_is_taken_back(root: Path) -> None:
    test = write_test(diagnosis(root), bench(root), says(GOOD_TEST))
    before = Desk(root).read(METRICS)
    useless = FixReply(edits=[Edit(find="label: Net revenue", replace="label: Net sales")], why="A label.")
    assert write_fix(diagnosis(root), test, bench(root), says(useless, useless, useless)) is None
    assert Desk(root).read(METRICS) == before


def test_a_repaired_fault_is_proposed_with_its_new_test(root: Path) -> None:
    done = repair(diagnosis(root), shop(root, GOOD_TEST, GOOD_FIX))
    assert (done.outcome, done.gate.passed) == ("proposed", True)
    assert FAULT.find in Desk(root).read(METRICS)
    assert "found-d-0123456789ab" in {case.id for case in read_cases(root / KNOWN / "sales_chat")}


# --- the gate -----------------------------------------------------------------------------------

def test_a_fix_that_lowers_the_hidden_set_is_refused_and_taken_back(root: Path) -> None:
    """It repairs the fault, but the word "turnover", which only a hidden case uses, is lost on the way."""
    before = Desk(root).read(METRICS)
    words = "[sales, revenue, turnover, total sales,"
    harmful = FixReply(edits=[*GOOD_FIX.edits, Edit(find=words, replace="[sales, revenue, total sales,")],
                       why="It sums the quantity again.")
    done = repair(diagnosis(root), shop(root, GOOD_TEST, harmful))
    assert (done.outcome, done.why) == ("dropped", "the hidden set dropped")
    assert (done.gate.known.lost, done.gate.hidden.lost) == (0, 1)
    assert Desk(root).read(METRICS) == before
    assert not list((root / KNOWN).rglob("found-*.yaml"))


def measured(known: list[bool], hidden: list[bool], cost: float = 1.0, seconds: float = 1.0) -> Measured:
    def outcomes(name: str, passed: list[bool]) -> list[Outcome]:
        return [Outcome(f"{name}-{n}", "", () if ok else ("bad",)) for n, ok in enumerate(passed)]
    first, *rest = outcomes("known", known)
    return Measured([Outcome(first.id, "", first.failures, cost, seconds), *rest], outcomes("hidden", hidden))


@pytest.mark.parametrize(("after", "new_test_passes", "why"), [
    (measured([True, True], [True]), True, ()),
    (measured([True, True], [True], cost=1.1, seconds=1.1), True, ()),
    (measured([True, True], [True]), False, ("the new test does not pass",)),
    (measured([True, False], [True]), True, ("a known case passed before and fails now",)),
    (measured([True, True], [False]), True, ("the hidden set dropped",)),
    (measured([True, True], [True], cost=1.2), True, ("the cost grew by more than 10%",)),
    (measured([True, True], [True], seconds=1.2), True, ("the time grew by more than 10%",))])
def test_every_reason_of_the_gate(root: Path, after: Measured, new_test_passes: bool, why: tuple) -> None:
    gate = Gate(Runner(root, DB, {}), METRICS)
    assert gate.judge(measured([True, True], [True]), after, new_test_passes).refused_for == why


def test_a_case_won_does_not_pay_for_a_case_lost(root: Path) -> None:
    gate = Gate(Runner(root, DB, {}), METRICS)
    result = gate.judge(measured([True, False], [True]), measured([False, True], [True]), True)
    assert (result.known.before, result.known.after, result.known.lost, result.passed) == (1, 1, 1, False)


# --- the hidden set ------------------------------------------------------------------------------

def hidden_files_opened(work: Any) -> list[str]:
    OPENED.clear()
    WATCH["on"] = True
    try:
        work()
    finally:
        WATCH["on"] = False
    return [path for path in OPENED if "hidden" in Path(path).parts]


def test_the_writer_and_the_fixer_never_open_the_hidden_set(root: Path) -> None:
    def work() -> None:
        test = write_test(diagnosis(root), bench(root), says(GOOD_TEST))
        assert write_fix(diagnosis(root), test, bench(root), says(GOOD_FIX)) is not None

    assert hidden_files_opened(work) == []
    assert any("known" in Path(path).parts for path in OPENED)               # the watch itself works
    assert hidden_files_opened(lambda: Gate(Runner(root, DB, {}), METRICS)) != []


def test_no_prompt_of_the_writing_model_holds_a_hidden_input(root: Path) -> None:
    writer = says(GOOD_TEST, GOOD_FIX)
    repair(diagnosis(root), Workshop(root, DB, {GEMMA: Broken(), DEEPSEEK: Both(writer)}))
    asked = "\n".join(str(call["messages"]) for call in writer.calls)
    hidden = [case.input for folder in (root / "eval/datasets/improvement/hidden").iterdir()
              for case in read_cases(folder)]
    assert len(writer.calls) == 2 and hidden and not [text for text in hidden if text in asked]


# --- what is dropped before any model is asked --------------------------------------------------

@pytest.mark.parametrize(("changes", "why"), [
    ({"fault": "not_in_files", "file": None, "file_hash": None}, "a person must look at the code"),
    ({"file": "specs/investigate.yaml"}, "no file that the team may change for sales_chat"),
    ({"file": "specs/documents.yaml"}, "no file that the team may change for sales_chat"),
    ({"file_hash": "0" * 12}, "the file changed after the diagnosis")])
def test_a_diagnosis_that_cannot_be_worked_on_asks_no_model(root: Path, changes: dict, why: str) -> None:
    done = repair(diagnosis(root, **changes), shop(root))
    assert done.outcome == "dropped" and why in done.why


# --- the note -----------------------------------------------------------------------------------

def test_the_note_reaches_the_result_file_and_the_pull_request(root: Path) -> None:
    done = repair(diagnosis(root), shop(root, GOOD_TEST, GOOD_FIX))
    note.write_results(note.Results(), root)
    note.add_notes([done], root)
    assert note.read_results(root).notes == [done]
    text = note.pull_request_text([done])
    assert all(words in text for words in (METRICS, "Hidden cases that pass", "found-d-0123456789ab"))
