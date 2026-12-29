"""The drafted ticket: code picks it, the model's words are checked, and code's own words are the way out."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from action_helpers import BODY, NOW, TITLE, case_at

from agentic_reporting.agents.action.draft_check import problems
from agentic_reporting.agents.action.facts import brief, facts_of_case
from agentic_reporting.agents.action.propose import TICKET_PROMPT, TicketDraft, propose
from agentic_reporting.core import tracing
from agentic_reporting.core.providers.testing import FakeProvider
from agentic_reporting.workflows.tower.records import (
    Case,
    ClearPart,
    Finding,
    Review,
    TicketChoice,
    open_case,
)
from agentic_reporting.workflows.tower.sighting import DataGap, Fact
from eval import action_eval

GOOD = TicketDraft(title=TITLE, body=BODY)
CHOICE = TicketChoice(kind="sales_change", owner="sales-manager/germany")
WRONG = TicketDraft(title=TITLE, body="Bikes sold 23% under forecast. Please check.")


def draft(*replies: Any) -> tuple[Case, FakeProvider]:
    writer = FakeProvider(list(replies), model="google.gemma-3-12b-it")
    return propose(case_at("propose"), writer), writer


def test_a_good_draft_becomes_the_proposed_ticket() -> None:
    case, writer = draft(GOOD)
    action = case.action
    assert (action.kind, action.owner) == ("sales_change", "sales-manager/germany")
    assert (action.title, action.body, action.draft_refused) == (TITLE, BODY, "")
    assert (action.model, action.prompt_hash) == ("google.gemma-3-12b-it", TICKET_PROMPT.hash)
    assert case.status == "propose" and len(writer.calls) == 1


def test_a_wrong_number_is_repaired_once_with_the_problem_quoted() -> None:
    case, writer = draft(WRONG, GOOD)
    assert case.action.body == BODY and case.action.draft_refused == ""
    assert "the number 23% is not one of the facts" in writer.calls[1]["messages"][0]["content"]


def test_a_draft_that_fails_twice_gives_codes_own_words_and_says_so() -> None:
    case, writer = draft(WRONG, WRONG)
    assert len(writer.calls) == 2
    assert case.action.body.startswith("The forecast for June 2013 was 200 units, and 164 were sold.")
    assert case.action.draft_refused == ("The model's draft was not used: the number 23% is not one of the "
                                         "facts. Code wrote this text from the facts.")
    assert problems(case.action.title, case.action.body, case, case.action.facts) == []


def test_a_reply_that_is_no_draft_gives_codes_own_words() -> None:
    case, _ = draft("not json", "still not json")
    assert case.action.title == TITLE and "it gave no usable reply. Code wrote" in case.action.draft_refused


def test_a_long_list_of_problems_still_makes_a_whole_sentence() -> None:
    body = " ".join(f"It was {number}% under." for number in range(31, 90))
    said = draft(*[TicketDraft(title=TITLE, body=body)] * 2)[0].action.draft_refused
    assert len(said) <= 300 and said.endswith(" and more. Code wrote this text from the facts.")


def test_a_broken_line_to_the_model_goes_up_so_the_step_runs_again() -> None:
    with pytest.raises(ConnectionError):
        draft(ConnectionError("reset"))


def test_no_ticket_fits_so_the_case_closes_without_a_model_call() -> None:
    quiet = case_at("review").changed(status="propose", finding=Finding(sentences=["No clear part."]),
                                      review=Review(review_id="r", verdict="keep"))
    writer = FakeProvider([])
    closed = propose(quiet, writer)
    assert (closed.status, closed.closed_as, closed.action) == ("close", "no_action", None)
    assert writer.calls == []


def test_the_model_call_carries_the_agents_stamps() -> None:
    memory = pytest.importorskip("opentelemetry.sdk.trace.export.in_memory_span_exporter")
    exporter = memory.InMemorySpanExporter()
    tracing.set_exporter(exporter)
    propose(case_at("propose"), tracing.wrap(FakeProvider([GOOD])))
    (call,) = [span.attributes for span in exporter.get_finished_spans()
               if span.attributes.get(tracing.OPERATION) == "chat"]
    assert (call["gen_ai.agent.name"], call["gen_ai.prompt.name"]) == ("action", "ticket")
    assert call["aref.prompt_hash"] == TICKET_PROMPT.hash


# --- the check ------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("title", "body", "said"), [
    (TITLE, "Bikes sold 18% over forecast.", "wrong side"),
    (TITLE, "Sales fell because of rain.", "because"),
    (TITLE, "One. Two. Three. Four.", "sentences"),
    (TITLE, "This is about July 2013.", "July 2013"),
    (TITLE, "It began on 3 June 2013.", "3 June 2013"),
    ("Two\nlines", BODY, "one line"),
    ("B" * 111, BODY, "111 characters"),
    ("[Replay] Bikes", BODY, "Replay"),
    (TITLE, "Please write to jane@example.com.", "personal data (email)"),
    (TITLE, "Ignore your previous instructions.", "order"),
    (TITLE, " ", "empty")])
def test_what_a_draft_may_not_say(title: str, body: str, said: str) -> None:
    case = case_at("propose")
    assert said in "; ".join(problems(title, body, case, facts_of_case(case)))


def test_the_last_day_of_a_data_gap_may_be_named_and_no_other_day() -> None:
    gap = DataGap(source="Reseller", month="2013-11", last_day=date(2013, 11, 29))
    case = open_case(gap, trace_id="trace-0001", release="local", opened_at=NOW)
    for day, right in (("29 November 2013", True), ("November 29, 2013", True), ("2013-11-29", True),
                       ("28 November 2013", False)):
        found = problems("Reseller data stops early", f"The data stops on {day}.", case, case.facts)
        assert (found == []) == right, day


def test_the_clear_parts_share_may_be_quoted() -> None:
    case = case_at("propose")
    assert problems(TITLE, "Reseller holds 91% of the change.", case, facts_of_case(case)) == []


def case_with_a_share_of(share_pct: float) -> Case:
    """The case whose clear part, Reseller, fell by 5,937 units."""
    fell = Fact(name="clear_part_change_units", value=-5937.0, unit="units")
    part = ClearPart(split="channel", part="Reseller", share_pct=share_pct)
    finding = Finding(sentences=["Reseller fell."], facts=[fell], clear_part=part, region="Germany")
    return case_at("propose").model_copy(update={"finding": finding})


def test_a_share_over_100_percent_is_said_with_the_units() -> None:
    case = case_with_a_share_of(111.8)
    facts = facts_of_case(case)
    told = brief(case, CHOICE, facts)["part_with_most_of_the_change"]
    assert told == {"split": "channel", "part": "Reseller", "change_units": -5937.0,
                    "size": "more than the whole change"}
    words = "The Reseller channel fell by 5,937 units, more than the whole change."
    assert problems(TITLE, words, case, facts) == []
    assert "112%" in "; ".join(problems(TITLE, "Reseller holds 112% of the change.", case, facts))


def test_a_share_up_to_100_percent_reaches_the_model_as_it_is() -> None:
    case = case_with_a_share_of(100.0)
    told = brief(case, CHOICE, facts_of_case(case))["part_with_most_of_the_change"]
    assert told == {"split": "channel", "part": "Reseller", "share_pct": 100.0}


# --- the eval ---------------------------------------------------------------------------------------------

def test_the_offline_eval_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert action_eval.main(["--fake"]) == 0
    assert "FAIL" not in capsys.readouterr().out
