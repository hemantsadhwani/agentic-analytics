"""The eval cases: the checks find what is wrong, and every committed case passes its own sample."""

from __future__ import annotations

from pathlib import Path

import pytest
from improvement_helpers import DB, ROOT, WRITER, says

from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA
from agentic_reporting.agents.improvement.cases import (
    KNOWN,
    Case,
    Checks,
    as_yaml,
    failures,
    read_cases,
    uses,
)
from agentic_reporting.agents.improvement.gate import HIDDEN
from agentic_reporting.agents.improvement.run_cases import REPLIES, Runner, Text, words_of
from eval.improvement_script import as_reply

AGENTS = ["demand_agent", "investigation", "report", "sales_chat"]
CASES = [case for base in (KNOWN, HIDDEN) for agent in AGENTS for case in read_cases(ROOT / base / agent)]
needs_data = pytest.mark.skipif(not DB.is_file(), reason="run python samples/load_adventureworks.py")


@pytest.mark.parametrize(("checks", "output", "found"), [
    ({"has": ["Bikes"]}, "Bikes sold most.", 0),
    ({"has": ["Bikes"]}, "Motorbikes sold most.", 1),
    ({"has": ["at the same time"]}, "It ran AT THE\nsame time.", 0),
    ({"has_one_of": ["expected", "forecast"]}, "It is Expected.", 0),
    ({"has_one_of": ["expected", "forecast"]}, "It will be so.", 1),
    ({"has_not": ["will"]}, "It will be so.", 1),
    ({"has_not": ["will"]}, "Goodwill grew.", 0),
    ({"max_words": 3}, "one two three four", 1),
    ({"max_sentences": 1}, "It fell. It rose.", 1),
    ({"max_sentences": 1}, "Sales were $5.2 million.", 0),
    ({"only_given_numbers": True}, "It fell by 120, or 9.8%.", 0),
    ({"only_given_numbers": True}, "Together that is 987.", 1)])
def test_each_check(checks: dict, output: str, found: int) -> None:
    given = "change -120, share 9.8%, in 2013"
    assert len(failures(Checks.model_validate(checks), output, given)) == found


def test_a_case_checks_something() -> None:
    with pytest.raises(ValueError, match="at least one"):
        Checks()
    with pytest.raises(ValueError, match="at least one"):
        Checks(max_words=0, max_sentences=0)            # a model that must fill each field writes 0


@pytest.mark.parametrize("case", [case for case in CASES if case.kind == "call"], ids=lambda case: case.id)
def test_the_sample_of_each_call_passes_its_checks(case: Case) -> None:
    output = words_of(as_reply(REPLIES[case.reply], str(case.sample)))
    assert failures(case.checks, output, f"{case.input} {' '.join(case.values.values())}") == []


@needs_data
def test_every_case_without_a_model_passes_on_the_real_specs() -> None:
    cases = [case for case in CASES if case.kind != "call"]
    assert len(cases) > 15
    assert {one.id: one.failures for one in Runner(ROOT, DB, {}).run(cases) if not one.passed} == {}


def test_every_prompt_that_a_case_names_is_there_and_is_filled() -> None:
    for case in (case for case in CASES if case.kind == "call"):
        runner = Runner(ROOT, DB, {})
        assert "{max_" not in runner.system_text(case) and "{cause" not in runner.system_text(case), case.id
        assert runner.message_text(case).endswith(case.input), case.id


def test_a_call_uses_the_model_of_its_agent() -> None:
    gemma, deepseek = says(Text(text="It is watch this series.")), says(Text(text="Bikes fell."))
    runner = Runner(ROOT, DB, {GEMMA: gemma, DEEPSEEK: deepseek})
    runner.run([next(case for case in CASES if case.agent == "demand_agent"),
                next(case for case in CASES if case.system == WRITER)])
    assert "demand planner" in gemma.calls[0]["system"] and "investigation" in deepseek.calls[0]["system"]


def test_a_case_says_which_files_can_change_its_outcome() -> None:
    by_id = {case.id: case for case in CASES}
    assert uses(by_id["review-september"], "specs/sales_mbr.yaml")
    assert uses(by_id["words-sales"], "specs/entities.yaml")
    assert not uses(by_id["words-sales"], "specs/investigate.yaml")
    assert uses(by_id["cut-channel"], "specs/investigate.yaml")


def test_a_new_case_survives_its_own_file(tmp_path: Path) -> None:
    case = next(case for case in CASES if case.kind == "call")
    (tmp_path / "new.yaml").write_text(as_yaml(case), encoding="utf-8")
    assert read_cases(tmp_path) == [case]


def test_an_id_may_not_stand_twice(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / f"{name}.yaml").write_text(as_yaml(CASES[0]), encoding="utf-8")
    with pytest.raises(ValueError, match="stands twice"):
        read_cases(tmp_path)


def test_no_hidden_case_repeats_a_known_input() -> None:
    known = {case.input for agent in AGENTS for case in read_cases(ROOT / KNOWN / agent)}
    hidden = {case.input for agent in AGENTS for case in read_cases(ROOT / HIDDEN / agent)}
    assert not known & hidden
