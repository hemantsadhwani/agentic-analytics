"""Code first, the planner only when needed (``agents/investigation/code_first.py``, ADR-0035): code
measures every split, shows those where one part stands out, and asks the planner for round 2
only when none does. Offline: scripted providers, AdventureWorks."""

from __future__ import annotations

from typing import Any

import pytest
from investigate_helpers import AW, Q1, RoleFake, ask, follow, investigator, make_run, summary

from agentic_reporting.agents.investigation import code_first
from agentic_reporting.agents.investigation.plan import Cut, Member, Within
from agentic_reporting.agents.investigation.playbook import load
from agentic_reporting.agents.investigation.wire import WireInvestigation

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

COUNTRY = "Why did Bikes sales in Europe fall in June 2012?"            # x01: United Kingdom
NOBODY = "Why did total units of Components grow in January 2013?"       # no part of any split stands out
PERCENT = "Why did gross margin percent change in Q1 2013?"
PLANNING = {"Plan", "CutPicks", "DrillPicks", "FollowUp"}


def run_it(question: str, mode: str = "when_needed", **scripts: Any) -> tuple[WireInvestigation, RoleFake]:
    p = RoleFake(**scripts)
    a = ask(question, investigator(p, planner_mode=mode))
    assert a.status == "answered", a.text
    return WireInvestigation.model_validate(a.investigation), p


def split_titles(w: WireInvestigation) -> list[str]:
    return [f.title.split(" by ", 1)[1] for f in w.findings
            if f.agent == "sales" and "inside" not in f.title]


# --- the rule --------------------------------------------------------------------------------------

def a_cut(*changes: tuple[str, float], within: Within | None = None, status: str = "ok") -> Cut:
    return Cut(dimension="colour", dimension_label="colour", within=within, status=status,
               members=[Member(label=n, a=1000.0, b=1000.0 + c, change=c) for n, c in changes])


@pytest.fixture(scope="module")
def fell() -> Any:
    """A run whose total fell; ``scaled`` turns shares of that fall into a cut."""
    return make_run(COUNTRY, RoleFake())


def scaled(run: Any, *shares: tuple[str, float], **kw: Any) -> Cut:
    return a_cut(*((n, s * run.total.change) for n, s in shares), **kw)


@pytest.mark.parametrize(("shares", "part"), [
    ([("Red", 0.8), ("Blue", 0.2)], "Red"),
    ([("Red", 0.5), ("Blue", 0.25), ("Black", 0.25)], "Red"),
    ([("Red", 1.3), ("Blue", -0.3)], "Red"),                       # the other part moved the other way
    ([("Red", 0.49), ("Blue", 0.2), ("Black", 0.31)], None),       # under half
    ([("Red", 0.55), ("Blue", 0.45)], None),                       # not far enough ahead
    ([("Red", 1.0)], None),                                        # one part says nothing about where
    ([("No Discount", 0.97), ("Volume Discount", 0.03)], None),    # the baseline is not a place
])
def test_a_part_stands_out_when_it_holds_half_and_leads(fell: Any, shares: list, part: str | None) -> None:
    top = code_first.stand_out(fell, scaled(fell, *shares))
    assert (top.part if top else None) == part


def test_a_drill_down_or_a_split_that_did_not_add_up_never_stands_out(fell: Any) -> None:
    clear = [("Red", 0.9), ("Blue", 0.1)]
    inside = Within(dimension="channel", member="Reseller")
    assert code_first.stand_out(fell, scaled(fell, *clear, within=inside)) is None
    assert code_first.stand_out(fell, scaled(fell, *clear, status="inconsistent")) is None
    assert code_first.stand_out(fell, None) is None


# --- the three modes -------------------------------------------------------------------------------

def test_a_driver_off_the_standard_splits_is_found_with_no_planning_call() -> None:
    w, p = run_it(COUNTRY, Summary=[summary("United Kingdom moved most.")] * 2)
    assert not PLANNING & set(p.asked)
    assert "sales territory country" in split_titles(w)
    assert w.plan_source == "standard"
    assert w.plan_note == ("Planner not needed: United Kingdom holds more than the whole fall "
                           "(by sales territory country).")
    second = [t for t in w.tasks if t.round == 2]
    assert second and all("the planner was not needed" in t.note or "playbook rule" in t.note
                          for t in second)


@pytest.mark.parametrize(("share", "said"), [(0.9, "holds 90% of the fall"), (1.0, "holds 100% of the fall"),
                                             (1.028, "holds more than the whole fall")])
def test_a_share_over_100_percent_is_said_in_words(fell: Any, share: float, said: str) -> None:
    top = code_first.StandOut(cut="channel", split="channel", part="Reseller", share=share, values=(9.0, 0.0))
    assert code_first.why(fell, top) == f"Planner not needed: Reseller {said} (by channel)."


def test_only_splits_that_stand_out_join_the_standard_ones_and_none_says_the_same() -> None:
    w, _ = run_it(COUNTRY)
    titles = split_titles(w)
    assert titles[:3] == ["channel", "product subcategory", "promotion type"]     # always shown
    assert "sales territory region" not in titles      # United Kingdom again, the same rows
    assert "product model" not in titles               # no model stands out
    assert len(w.tasks[0].steps) == 8                  # and still every split was measured


def test_the_planner_plans_round_2_when_no_part_stands_out() -> None:
    w, p = run_it(NOBODY, FollowUp=[follow()])
    assert p.asked.count("FollowUp") == 1 and "Plan" not in p.asked
    assert w.plan_note == "Planner called: no part of any split stands out."
    assert w.plan_source == "planner"


def test_a_failed_planner_still_gives_the_standard_second_round() -> None:
    w, p = run_it(NOBODY)                              # no script: the FollowUp call fails
    assert "FollowUp" in p.asked and w.plan_source == "standard"
    assert any(t.round == 2 for t in w.tasks) and w.status == "done"


def test_a_percent_has_no_shares_so_the_planner_is_asked() -> None:
    w, p = run_it(PERCENT, FollowUp=[follow()])
    assert "FollowUp" in p.asked and w.plan_note.startswith("Planner called")


def test_never_asks_no_planner_even_when_nothing_stands_out() -> None:
    w, p = run_it(NOBODY, mode="never")
    assert not PLANNING & set(p.asked) and w.plan_note.startswith("Planner switched off")


def test_always_is_the_product_before_the_change() -> None:
    w, p = run_it(Q1, mode="always")
    assert p.asked[0] == "Plan" and w.plan_note == ""
    assert "plan_note" not in w.model_dump()           # the same JSON as before the field existed


# --- the setting -----------------------------------------------------------------------------------

def test_the_playbook_says_when_needed_and_the_environment_can_switch_back(monkeypatch: Any) -> None:
    pb = load()
    monkeypatch.delenv(code_first.ENV, raising=False)
    assert code_first.mode_of(pb) == "when_needed"
    monkeypatch.setenv(code_first.ENV, "always")
    assert code_first.mode_of(pb) == "always"
    assert code_first.mode_of(pb, "never") == "never"
    monkeypatch.setenv(code_first.ENV, "sometimes")
    with pytest.raises(ValueError, match="use one of when_needed, always, never"):
        code_first.mode_of(pb)
