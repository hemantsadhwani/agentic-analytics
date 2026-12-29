"""The planted-fault proof: its list is fixed, its scoring sees a miss and a bad fix, and it stops in time."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from improvement_helpers import DB, ROOT, says, the_fault

from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA
from agentic_reporting.agents.improvement.cases import failures
from agentic_reporting.agents.improvement.files import check_path
from agentic_reporting.agents.improvement.run_cases import REPLIES, Text, words_of
from eval import improvement_faults, improvement_proof
from eval.improvement_faults import load_faults, plant, scratch_copy
from eval.improvement_proof import Metered, OverBudget, reached, run_fault
from eval.improvement_script import Script, ScriptedModel, as_reply

FAULTS = load_faults()
needs_data = pytest.mark.skipif(not DB.is_file(), reason="run python samples/load_adventureworks.py")


def score(name: str, **script: Any) -> improvement_proof.Score:
    fault = the_fault(name)
    return run_fault(fault, dict.fromkeys((GEMMA, DEEPSEEK), ScriptedModel(fault, Script(**script))))


# --- the list -----------------------------------------------------------------------------------

def test_twenty_faults_in_files_that_the_team_may_change() -> None:
    assert len(FAULTS) == 20 and len({fault.id for fault in FAULTS}) == 20
    assert all(check_path(fault.file) for fault in FAULTS)
    assert {fault.agent for fault in FAULTS} == {"sales_chat", "investigation", "report", "demand_agent"}


def test_a_list_changed_after_its_hash_is_refused(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = tmp_path / "faults.sha256"
    stale.write_text("0" * 64, encoding="utf-8")
    monkeypatch.setattr(improvement_faults, "HASH", stale)
    with pytest.raises(SystemExit, match="changed after it was hashed"):
        load_faults()


@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: fault.id)
def test_each_fault_still_fits_into_its_file(fault: improvement_faults.Fault) -> None:
    with scratch_copy() as root:
        plant(fault, root)
        assert fault.put in (root / fault.file).read_text(encoding="utf-8")


@pytest.mark.parametrize("fault", [one for one in FAULTS if one.bad_reply], ids=lambda fault: fault.id)
def test_the_checks_see_the_bad_reply_and_take_the_good_one(fault: improvement_faults.Fault) -> None:
    for case in fault.symptoms:
        given = f"{case.input} {' '.join(case.values.values())}"
        bad = words_of(as_reply(REPLIES[case.reply], str(fault.bad_reply)))
        good = words_of(as_reply(REPLIES[case.reply], str(case.sample)))
        assert failures(case.checks, bad, given), case.id
        assert not failures(case.checks, good, given), case.id


def test_the_team_gets_no_copy_of_the_fault_list() -> None:
    with scratch_copy() as root:
        names = {path.name for path in root.rglob("*") if path.is_file()}
        assert "cases.yaml" in names and "faults.yaml" not in names
        assert not [name for name in names if name.endswith(".py")]


# --- the scoring --------------------------------------------------------------------------------

@needs_data
@pytest.mark.parametrize("name", ["metric-profit-word", "summary-cause", "note-verdict-words", "style-money"])
def test_a_team_that_works_well_finds_and_fixes(name: str) -> None:
    done = score(name)
    assert (done.found, done.right_class, done.fixed, done.bad_fix) == (True, True, True, False)


@needs_data
def test_a_diagnosis_of_another_file_is_a_miss() -> None:
    done = score("metric-profit-word", wrong_file="specs/entities.yaml")
    assert (done.found, done.fixed, done.bad_fix) == (False, False, False)


@needs_data
def test_a_fix_that_the_gate_lets_through_with_the_fault_still_there_is_a_bad_fix() -> None:
    """The word profit is right again, so the new test passes. Gross profit still means sales: the gate sees
    no loss, because that case failed before the fix too. The proof compares with the good files."""
    planted = the_fault("metric-profit-word").put
    half = planted.replace("profit, gross profit, total profit", "gross profit")
    done = score("metric-profit-word", put_instead=half)
    assert (done.found, done.fixed, done.bad_fix) == (True, False, True)


@needs_data
def test_a_fault_that_breaks_nothing_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    fault = the_fault("summary-cause").model_copy(update={"bad_reply": None})
    done = run_fault(fault, dict.fromkeys((GEMMA, DEEPSEEK), ScriptedModel(fault)))
    assert (done.broke, done.found) == (0, False)


@pytest.mark.parametrize(("found", "fixed", "bad_fixes", "passed"), [
    (14, 10, 1, True), (13, 10, 1, False), (14, 9, 1, False), (20, 20, 2, False)])
def test_the_marks_are_those_of_the_decision_page(found: int, fixed: int, bad_fixes: int,
                                                  passed: bool) -> None:
    assert reached({"found": found, "fixed": fixed, "bad_fixes": bad_fixes}) is passed
    page = next((ROOT / "docs" / "adr").glob("0058-*.md")).read_text(encoding="utf-8")
    for line in ("| Faults found | at least 14 of 20 |", "| Faults fixed | at least 10 of 20 |",
                 "| Bad fixes that pass the gate | at most 1 |"):
        assert line in page


# --- the runs -----------------------------------------------------------------------------------

@needs_data
def test_the_offline_run_says_that_it_proves_nothing_about_the_models(monkeypatch: pytest.MonkeyPatch,
                                                                      capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(improvement_proof, "NEEDED", {"found": 1, "fixed": 1, "bad_fixes": 0})
    monkeypatch.setattr(improvement_proof, "load_faults", lambda: [the_fault("cut-category-column")])
    assert improvement_proof.main(["--fake"]) == 0
    assert "NOTHING about the real models" in capsys.readouterr().out


def test_the_meter_stops_before_the_call_that_would_pass_the_limit() -> None:
    model, spent = says(Text(text="a"), Text(text="b")), [0.5]
    call = {"system": "", "messages": [], "max_tokens": 1, "schema": Text}
    assert Metered(model, spent, 0.6).complete(**call).parsed.text == "a"
    with pytest.raises(OverBudget):
        Metered(model, spent, 0.5).complete(**call)
    assert len(model.calls) == 1


def test_a_finished_proof_does_not_run_again(tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture) -> None:
    done = tmp_path / "improvement_proof.json"
    done.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(improvement_proof, "RESULT", done)
    assert improvement_proof.main([]) == 2
    assert "the proof runs once" in capsys.readouterr().out


def test_the_list_file_says_what_each_field_is() -> None:
    text = improvement_faults.FAULTS.read_text(encoding="utf-8")
    assert text.startswith("# The planted faults") and len(yaml.safe_load(text)["faults"]) == 20
