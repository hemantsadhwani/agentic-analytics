"""What a ticket says about the part with most of the change: code writes it, and the model may not.

The five cases ``...:dev`` of the eval file are tickets of the first run on real models (dev, 29 Dec 2026).
Four of them said something untrue, and every number in them was one of the facts.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from action_helpers import TITLE, case_at

from agentic_reporting.agents.action.draft_check import problems
from agentic_reporting.agents.action.facts import opening_length, part_sentence
from agentic_reporting.agents.action.propose import TicketDraft, propose
from agentic_reporting.core.providers.testing import FakeProvider
from agentic_reporting.workflows.tower.records import Case, ClearPart, Finding, TicketChoice
from agentic_reporting.workflows.tower.sighting import Fact
from eval.action_eval import CASES, case_of

DEV = {row["id"]: row for row in json.loads(CASES.read_text(encoding="utf-8"))["cases"]
       if row["id"].endswith(":dev")}
SAID = {
    "Components|Central:2013-09:dev":
        "The Silver colour fell by 33 units from the month before, more than the whole change.",
    "Components|United Kingdom:2013-07:dev":
        "The Mountain Frames subcategory fell by 13 units from the month before, 86.7% of the change.",
    "Bikes|United Kingdom:2013-09:dev":
        "The Reseller channel fell by 229 units from the month before, 93.5% of the change.",
    "Accessories|United Kingdom:2013-07:dev": "",
    "Clothing|United Kingdom:2013-07:dev":
        "The Reseller channel fell by 86 units from the month before, 95.6% of the change."}
CHOICE = TicketChoice(kind="sales_change", owner="sales-manager/germany")
OPENING = "Bikes in Germany sold 18% under forecast."


def drafted(case: Case, *openings: str) -> Any:
    """The proposed ticket when the model writes these openings, one after the other."""
    writer = FakeProvider([TicketDraft(title=case.title, opening=text) for text in openings])
    return propose(case, writer).action


def case_with(part: str = "Reseller", *, split: str = "channel", share_pct: float = 91.4,
              units: float | None = -5937.0) -> Case:
    """Bikes in Germany, with this part as the one with most of the change."""
    facts = [] if units is None else [Fact(name="clear_part_change_units", value=units, unit="units")]
    clear = ClearPart(split=split, part=part, share_pct=share_pct)
    finding = Finding(sentences=["Sales fell."], facts=facts, clear_part=clear, region="Germany")
    return case_at("propose").model_copy(update={"finding": finding})


# --- the five tickets of dev ----------------------------------------------------------------------------

@pytest.mark.parametrize("name", SAID)
def test_a_good_opening_is_followed_by_codes_sentences(name: str) -> None:
    case = case_of(DEV[name])
    ask = "raise this series at the next model review" if case.review.verdict == "re_evaluate" \
        else "check what changed there"
    action = drafted(case, f"{case.title}.")
    expected = [f"{case.title}.", SAID[name], f"Please {ask}."]
    assert (action.body, action.draft_refused) == (" ".join(filter(None, expected)), "")


@pytest.mark.parametrize("name", SAID)
def test_the_sentence_that_the_model_wrote_on_dev_is_refused(name: str) -> None:
    case, copied = case_of(DEV[name]), DEV[name]["copied"]
    action = drafted(case, copied, copied)
    assert "code adds the part" in action.draft_refused
    assert copied not in action.body
    assert ("whole change" in action.body) == (DEV[name]["clear_part"]["share_pct"] > 100)
    assert SAID[name] in action.body


def test_a_repair_that_leaves_the_part_out_is_used() -> None:
    row = DEV["Bikes|United Kingdom:2013-09:dev"]
    case = case_of(row)
    action = drafted(case, f"{case.title}. {row['copied']}", f"{case.title}.")
    assert action.draft_refused == "" and "fell by 229 units" in action.body


# --- the sentence of code -------------------------------------------------------------------------------

def test_a_share_over_100_percent_is_said_in_words() -> None:
    assert part_sentence(case_with(share_pct=111.8)) == \
        "The Reseller channel fell by 5,937 units from the month before, more than the whole change."


def test_a_share_of_100_percent_is_a_number_and_a_rise_is_a_rise() -> None:
    assert part_sentence(case_with(share_pct=100.0, units=1733.0)) == \
        "The Reseller channel rose by 1,733 units from the month before, 100% of the change."


@pytest.mark.parametrize("part", ["NA", "(none)", "", "None", "Unknown"])
def test_a_part_without_a_name_gets_no_sentence(part: str) -> None:
    assert part_sentence(case_with(part, split="colour")) == ""


def test_a_part_without_its_units_gets_no_sentence() -> None:
    assert part_sentence(case_with(units=None)) == ""


# --- what the model may not write -----------------------------------------------------------------------

@pytest.mark.parametrize(("opening", "said"), [
    ("Reseller sales were low.", "do not write about 'Reseller'"),
    ("One channel was low.", "do not write about 'channel'"),
    ("Most of the split was low.", "do not write 'split'"),
    ("It was more than the whole change.", "do not write 'whole change'"),
    ("Sales fell by 5,937 units.", "the number 5,937 is not one of the facts"),
    ("Please look at it.", "do not ask for anything"),
    ("Check what changed there.", "do not ask for anything")])
def test_the_part_and_the_ask_are_left_to_code(opening: str, said: str) -> None:
    assert said in "; ".join(problems(TITLE, opening, case_with(), CHOICE))


def test_a_part_whose_name_is_also_what_was_sold_may_be_named() -> None:
    assert problems(TITLE, OPENING, case_with("Germany", split="region"), CHOICE) == []


def test_the_model_is_not_told_about_the_part() -> None:
    writer = FakeProvider([TicketDraft(title=TITLE, opening=OPENING)])
    propose(case_with(), writer)
    (call,) = writer.calls
    told = call["system"] + call["messages"][0]["content"]
    assert "Reseller" not in told and "5937" not in told and "clear_part" not in told


# --- how long the opening may be, as the prompt says it --------------------------------------------------

def test_the_prompt_asks_for_exactly_one_sentence_when_code_adds_two() -> None:
    """On the real model "at most 1" got two sentences in 4 of 21 cases (the release gate, 29 Dec 2026)."""
    assert opening_length(case_with(), CHOICE) == "exactly one short sentence"
    assert opening_length(case_with("NA"), CHOICE) == "at most 2 short sentences"
