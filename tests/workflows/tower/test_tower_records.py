"""The case record of the Sales Control Tower: its moves, its title, its ticket, what it refuses."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import product
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from agentic_reporting.agents.report.approval import REASON_CODES
from agentic_reporting.core.check import check_section
from agentic_reporting.core.demand_review import contract as demand_contract
from agentic_reporting.core.identity import ORG
from agentic_reporting.core.store.base import body_text, check_names
from agentic_reporting.workflows.tower import records
from agentic_reporting.workflows.tower.records import (
    Case,
    ClearPart,
    Decision,
    Finding,
    ProposedAction,
    Replay,
    Review,
    RuleResult,
    Ticket,
    case_id,
    choose_ticket,
    dedupe_key,
    is_legal_move,
    open_case,
    replaced_by,
)
from agentic_reporting.workflows.tower.sighting import DataGap, RangeMiss, plain_line, title_of

OPENED = datetime(2026, 12, 29, 20, 30, tzinfo=UTC)
MISS = RangeMiss(series="Bikes|Germany", month="2013-06", forecast=200, actual=164)
GAP = DataGap(source="Reseller", month="2013-11", last_day=date(2013, 11, 29))
STANDS_OUT = Finding(sentences=["Sales fell by 36 units."], region="Germany",
                     clear_part=ClearPart(split="channel", part="Reseller", share_pct=91.0))
NOTHING_CLEAR = Finding(sentences=["No part holds most of the change."], region="Germany")
ACTION = ProposedAction(kind="sales_change", owner="sales-manager/germany", title="Bikes in Germany",
                        body="Bikes sold 36 units under forecast. Resellers hold 91% of it.")
APPROVED = Decision(decision="approve", by="u:ana", at=OPENED)
TICKET = Ticket(id="SCT-12", backend="jira", url="https://example.atlassian.net/browse/SCT-12")

LEGAL = {
    "outside_range": {("open", "investigate"), ("investigate", "review"), ("review", "propose"),
                      ("propose", "rules"), ("rules", "wait_for_person"), ("wait_for_person", "act"),
                      ("act", "close"), ("open", "close"), ("investigate", "close"), ("review", "close"),
                      ("propose", "close"), ("rules", "close"), ("wait_for_person", "close")},
    "data_gap": {("open", "investigate"), ("investigate", "propose"), ("propose", "rules"),
                 ("rules", "wait_for_person"), ("wait_for_person", "act"), ("act", "close"),
                 ("open", "close"), ("investigate", "close"), ("propose", "close"), ("rules", "close"),
                 ("wait_for_person", "close")},
}
STEPS = get_args(records.Step)


def a_case(sighting: RangeMiss | DataGap = MISS, **changes: Any) -> Case:
    """A case at any point of its life, checked as a stored one is."""
    opened = open_case(sighting, trace_id="abcd1234efgh", release="release-abc1234", opened_at=OPENED)
    return Case.model_validate({**opened.model_dump(), **changes})


# --- the moves ------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LEGAL)
@pytest.mark.parametrize(("now", "then"), list(product(STEPS, STEPS)))
def test_only_the_listed_moves_are_legal(kind: str, now: str, then: str) -> None:
    assert is_legal_move(kind, now, then) is ((now, then) in LEGAL[kind])


def test_a_case_moves_one_step_and_the_old_copy_stays_as_it_was() -> None:
    case = a_case()
    assert case.changed(status="investigate").status == "investigate"
    assert case.status == "open"


def test_a_case_refuses_an_illegal_move() -> None:
    with pytest.raises(ValueError, match="cannot move from open to act"):
        a_case().changed(status="act", decision=APPROVED)


def test_a_case_can_gain_a_finding_without_moving() -> None:
    assert a_case(status="investigate").changed(finding=STANDS_OUT).finding == STANDS_OUT


# --- the title --------------------------------------------------------------------------------------

@pytest.mark.parametrize(("series", "forecast", "actual", "title"), [
    ("Bikes|Germany", 200, 164, "Bikes in Germany sold 18% under forecast in June 2013"),
    ("Bikes|United Kingdom", 100, 130, "Bikes in the United Kingdom sold 30% over forecast in June 2013"),
    ("Components|Northwest", 445, 82, "Components in the US Northwest sold 82% under forecast in June 2013"),
    ("Clothing", 3856, 2370, "Clothing sold 39% under forecast in June 2013"),
    ("total", 11505, 9662, "All products sold 16% under forecast in June 2013"),
    ("Bikes", 1000, 999, "Bikes sold less than 1% under forecast in June 2013"),
    ("Bikes", 0, 12, "Bikes sold 12 units in June 2013, and the forecast was none"),
])
def test_the_title_says_who_sold_how_far_from_the_forecast(series: str, forecast: float, actual: float,
                                                           title: str) -> None:
    assert title_of(RangeMiss(series=series, month="2013-06", forecast=forecast, actual=actual)) == title


@pytest.mark.parametrize(("forecast", "actual"), [(3856, 2370), (100, 130), (11505, 9662)])
def test_the_number_checker_accepts_the_title_on_the_facts_of_the_case(forecast: float,
                                                                       actual: float) -> None:
    case = a_case(RangeMiss(series="Clothing", month="2013-06", forecast=forecast, actual=actual))
    facts = {fact.name: fact.value for fact in case.facts}
    assert check_section(case.title, facts, dates_ok=[2013]).ok


@pytest.mark.parametrize(("line", "said"), [
    ("By channel: Reseller -5,937 (111.8% of the fall); Internet +626 (moved the other way).",
     "By channel: Reseller -5,937 (more than the whole fall); Internet +626 (moved the other way)."),
    ("Reseller: 4,637 to 6,370, change +1,733, 125.7% of the rise",
     "Reseller: 4,637 to 6,370, change +1,733, more than the whole rise"),
    ("Bikes -120 (1,020.5% of Reseller's fall)", "Bikes -120 (more than the whole of Reseller's fall)"),
    ("Reseller accounts for 111.8% of the fall.", "Reseller accounts for more than the whole fall."),
    ("Reseller -100 (100.0% of the fall).", "Reseller -100 (100.0% of the fall)."),
    ("Reseller -259 (95.9% of the fall); Internet -11 (4.1% of the fall).",
     "Reseller -259 (95.9% of the fall); Internet -11 (4.1% of the fall).")])
def test_a_share_over_100_percent_is_said_in_plain_words(line: str, said: str) -> None:
    assert plain_line("total", "2013-06", line) == said


def test_the_title_of_a_data_gap_names_the_last_day() -> None:
    assert title_of(GAP) == "Reseller sales data for November 2013 stops on 29 November 2013"


def test_a_complete_month_is_no_data_gap() -> None:
    with pytest.raises(ValidationError, match="complete"):
        DataGap(source="Reseller", month="2013-11", last_day=date(2013, 11, 30))


# --- opening a case ----------------------------------------------------------------------------------

def test_a_new_case_is_open_and_closes_after_thirty_days() -> None:
    case = a_case()
    assert (case.status, case.kind, case.series, case.month) == ("open", "outside_range",
                                                                 "Bikes|Germany", "2013-06")
    assert case.closes_at == OPENED + timedelta(days=30)
    assert not case.replay


def test_a_new_case_keeps_the_figures_its_title_was_made_from() -> None:
    assert {fact.name: fact.value for fact in a_case().facts} == {
        "forecast_units": 200, "actual_units": 164, "under_forecast_pct": 18.0}


def test_one_live_case_for_each_series_and_month() -> None:
    key = dedupe_key("Bikes|Germany", "2013-06")
    assert key == dedupe_key("Bikes|Germany", "2013-06")
    others = {dedupe_key("Bikes|Germany", "2013-07"), dedupe_key("Bikes|France", "2013-06"),
              dedupe_key("Bikes|Germany", "2013-06", "r-1"), dedupe_key("Bikes|Germany", "2013-06", "r-2")}
    assert len(others | {key}) == 5


def test_the_id_of_a_case_comes_from_its_key_alone() -> None:
    other_figures = MISS.model_copy(update={"actual": 150})
    assert a_case().id == a_case(other_figures).id == case_id(dedupe_key("Bikes|Germany", "2013-06"))


def test_the_id_and_the_body_fit_the_state_store() -> None:
    case = a_case(status="close", closed_as="ticket_opened", finding=STANDS_OUT, action=ACTION,
                  decision=APPROVED, ticket=TICKET, outcome="cause_confirmed")
    check_names(case.owner, "case", case.id)
    body_text(case.body())
    assert Case.model_validate(case.body()) == case


# --- a replay of sample data --------------------------------------------------------------------------

VISITOR = "u:visitor-7f3a"


def a_replay(run: str, *, owner: str = "u:ana", minute: int = 0, **changes: Any) -> Case:
    """A replay case, opened ``minute`` minutes after the first one."""
    opened = open_case(MISS, trace_id="abcd1234efgh", release="release-abc1234",
                       opened_at=OPENED + timedelta(minutes=minute), replay=Replay(run=run, owner=owner))
    return Case.model_validate({**opened.model_dump(), **changes})


def test_each_replay_run_opens_its_own_case_for_who_started_it() -> None:
    first, second = a_replay("r-1"), a_replay("r-2")
    assert (first.replay, first.replay_run, first.owner) == (True, "r-1", "u:ana")
    assert (a_case().replay, a_case().replay_run, a_case().owner) == (False, "", "org")
    assert len({first.id, second.id, a_case().id}) == 3


def test_a_visitor_owner_fits_the_state_store() -> None:
    check_names(a_replay("r-1", owner=VISITOR).owner, "case")


def test_a_replay_case_closes_when_it_expires_after_seven_days() -> None:
    assert a_replay("r-1").closes_at == OPENED + timedelta(days=7)


def test_only_its_owner_decides_a_replay_case() -> None:
    assert a_replay("r-1", status="act", decision=APPROVED).said_yes
    with pytest.raises(ValidationError, match="only the owner"):
        a_replay("r-1", owner="u:ben", status="act", decision=APPROVED)


def test_a_visitor_can_never_cause_a_ticket() -> None:
    with pytest.raises(ValidationError, match="visitor decides nothing"):
        Decision(decision="approve", by=VISITOR, at=OPENED)


BEFORE_A_DECISION = ["open", "investigate", "review", "propose", "rules", "wait_for_person"]


@pytest.mark.parametrize("now", BEFORE_A_DECISION)
def test_a_new_waiting_case_closes_the_owners_older_undecided_one(now: str) -> None:
    old = a_replay("r-1", status=now)
    new = a_replay("r-2", minute=5, status="wait_for_person")
    assert replaced_by(new, [old, new]) == [old]
    assert old.changed(status="close", closed_as="not_decided").ticket is None


@pytest.mark.parametrize("now", BEFORE_A_DECISION[:-1])
def test_a_new_case_closes_nothing_before_it_waits(now: str) -> None:
    old = a_replay("r-1", status="wait_for_person")
    assert replaced_by(a_replay("r-2", minute=5, status=now), [old]) == []


@pytest.mark.parametrize("kept", [
    a_replay("r-1", owner="u:ben", status="wait_for_person"),
    a_replay("r-1", owner=VISITOR, status="wait_for_person"),
    a_replay("r-2", status="wait_for_person"),                             # the same run
    a_replay("r-3", minute=9, status="wait_for_person"),                   # a newer run
    a_replay("r-1", status="act", decision=APPROVED),                      # decided
    a_replay("r-1", status="close", closed_as="no_action"),
    a_case(status="wait_for_person"),                                      # a live case
])
def test_a_new_waiting_case_leaves_the_others_alone(kept: Case) -> None:
    assert replaced_by(a_replay("r-2", minute=5, status="wait_for_person"), [kept]) == []


def test_a_live_case_closes_no_replay() -> None:
    old = a_replay("r-1", status="wait_for_person")
    live = open_case(MISS, trace_id="abcd1234efgh", release="release-abc1234",
                     opened_at=OPENED + timedelta(minutes=5))
    assert replaced_by(Case.model_validate({**live.model_dump(), "status": "wait_for_person"}), [old]) == []


# --- what a case refuses ------------------------------------------------------------------------------

@pytest.mark.parametrize(("sighting", "changes", "why"), [
    (GAP, {"review": Review(review_id="r-1", verdict="keep")}, "only a case outside the range"),
    (MISS, {"status": "act"}, "needs a person's yes"),
    (MISS, {"ticket": TICKET}, "needs a person's yes"),
    (MISS, {"ticket": TICKET, "decision": Decision(decision="reject", by="u:ana", at=OPENED)},
     "needs a person's yes"),
    (MISS, {"outcome": "cause_confirmed"}, "outcome needs a ticket"),
    (MISS, {"status": "close"}, "says how it closed"),
    (MISS, {"closed_as": "no_action"}, "says how it closed"),
    (MISS, {"status": "close", "closed_as": "ticket_opened"}, "ticket_opened needs a ticket"),
    (MISS, {"status": "close", "closed_as": "no_action", "ticket": TICKET, "decision": APPROVED},
     "ticket_opened needs a ticket"),
    (MISS, {"status": "close", "closed_as": "not_decided", "decision": APPROVED}, "not_decided"),
    (MISS, {"status": "close", "closed_as": "rejected"}, "rejected"),
    (MISS, {"closes_at": OPENED + timedelta(days=60)}, "closes 30 days after"),
    (MISS, {"replay_run": "yesterday"}, "replay_run"),
    (MISS, {"replay_run": "r-1", "closes_at": OPENED + timedelta(days=7)}, "belongs to"),
    (MISS, {"owner": "u:ana"}, "belongs to"),
])
def test_a_case_that_contradicts_itself_is_refused(sighting: Any, changes: dict[str, Any],
                                                   why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        a_case(sighting, **changes)


def test_an_undecided_case_closes_as_not_decided_and_never_as_a_yes() -> None:
    closed = a_case(status="wait_for_person", action=ACTION).changed(status="close",
                                                                    closed_as="not_decided")
    assert closed.ticket is None and closed.decision is None


# --- which ticket ---------------------------------------------------------------------------------------

@pytest.mark.parametrize(("kind", "finding", "verdict", "expected"), [
    ("data_gap", STANDS_OUT, None, ("data_gap", "data-team")),
    ("data_gap", NOTHING_CLEAR, None, ("data_gap", "data-team")),
    ("outside_range", STANDS_OUT, "re_evaluate", ("model_review", "demand-planning")),
    ("outside_range", NOTHING_CLEAR, "re_evaluate", ("model_review", "demand-planning")),
    ("outside_range", STANDS_OUT, "watch", ("sales_change", "sales-manager/germany")),
    ("outside_range", STANDS_OUT, "keep", ("sales_change", "sales-manager/germany")),
    ("outside_range", STANDS_OUT, None, ("sales_change", "sales-manager/germany")),
    ("outside_range", NOTHING_CLEAR, "watch", None),
    ("outside_range", NOTHING_CLEAR, "keep", None),
    ("outside_range", NOTHING_CLEAR, None, None),
])
def test_code_chooses_the_ticket(kind: Any, finding: Finding, verdict: Any, expected: Any) -> None:
    choice = choose_ticket(kind, finding, verdict)
    assert (choice and (choice.kind, choice.owner)) == expected


@pytest.mark.parametrize(("region", "owner"), [("United Kingdom", "sales-manager/united-kingdom"),
                                               ("", "sales-manager/all-regions")])
def test_the_region_names_the_sales_manager(region: str, owner: str) -> None:
    finding = STANDS_OUT.model_copy(update={"region": region})
    assert choose_ticket("outside_range", finding, "keep").owner == owner


# --- the parts ------------------------------------------------------------------------------------------

def test_a_ticket_text_has_at_most_three_sentences() -> None:
    three = "Sales were 18.5% under forecast. Resellers hold most of it. Please look"
    assert ProposedAction.model_validate({**ACTION.model_dump(), "body": three}).body == three
    with pytest.raises(ValidationError, match="at most 3 sentences"):
        ProposedAction.model_validate({**ACTION.model_dump(), "body": three + ". Thank you."})


@pytest.mark.parametrize("fields", [
    {"decision": "edit", "reason": "wording"},                             # nothing was edited
    {"decision": "edit", "edited_title": "Bikes"},                         # no reason
    {"decision": "edit", "reason": "because", "edited_title": "Bikes"},    # not one of the codes
    {"decision": "approve", "edited_title": "Bikes"},                      # an edit called an approval
    {"decision": "approve", "reason": "wording"},
    {"decision": "approve", "by": "system:tower"},                         # only a person decides
])
def test_a_decision_that_is_not_clear_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Decision.model_validate({"by": "u:ana", "at": OPENED, **fields})


def test_an_edit_keeps_the_new_text_and_its_reason() -> None:
    edit = Decision(decision="edit", reason="wording", edited_title="Bikes, Germany", by="u:ana",
                    at=OPENED)
    case = a_case(status="wait_for_person", action=ACTION).changed(status="act", decision=edit)
    assert case.decision.edited_title == "Bikes, Germany"


def test_a_broken_rule_gives_its_reason() -> None:
    assert RuleResult(rule="daily_cap", passed=False, reason="5 tickets were opened today").reason
    with pytest.raises(ValidationError, match="reason"):
        RuleResult(rule="daily_cap", passed=False)


def test_a_review_was_asked_by_the_tower() -> None:
    assert Review(review_id="r-1", verdict="watch").asked_by == "system:tower"
    with pytest.raises(ValidationError):
        Review(review_id="r-1", verdict="watch", asked_by="u:ana")


# --- the lists this file copies from the code it may not import ------------------------------------------

def test_the_copied_lists_match_their_source() -> None:
    assert get_args(records.EditReason) == REASON_CODES
    assert get_args(records.Verdict) == get_args(demand_contract.Verdict)
    assert records.ORG == ORG
