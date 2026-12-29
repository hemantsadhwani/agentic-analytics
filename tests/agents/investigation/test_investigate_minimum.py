"""Round 1's minimum: code always runs the standard splits; the planner and the analyst's model
only add to them (Hemant, 16 Dec 2026: "Planner + code minimum").

Three arm C runs (144 answers) missed the main driver 3 times: the planner's ask to the sales
analyst was narrow ("across product categories") and the analyst's model picked no channel
split. Once the analyst's model call passed 15 s and the answer lost every split. Now a sales
task of code's own runs the first three standard cuts the scope allows, preset, with no model
call, in every plan source; the analyst's task adds other cuts and the drill-downs, chosen
among the movers of ALL round-1 cuts.
"""

from __future__ import annotations

import re
import threading
from typing import Any

import pytest
from investigate_helpers import (
    AW,
    DEC,
    Q1,
    RESELLER_NOTE,
    STANDARD_TASKS,
    RoleFake,
    ask,
    cuts,
    documents,
    drills,
    follow,
    investigator,
    make_run,
    plan,
    rag,
    summary,
)

from agentic_reporting.agents.investigation import planner, playbook
from agentic_reporting.agents.investigation.agents import sales_analyst
from agentic_reporting.agents.investigation.wire import WireInvestigation

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

EUROPE = "Why did total sales in Europe jump in Q1 2013?"           # case i10's shape
GERMANY = "Why did total units fall in Germany in November 2013?"   # case i06's shape
NARROW = ("sales", "Where across product categories did the change sit?")


def narrow(*summaries: str, **over: Any) -> RoleFake:
    """A planner whose only sales ask names product categories; the analyst picks only that."""
    scripts: dict[str, Any] = dict(
        Plan=[plan(NARROW, ("documents", "What was recorded in the two periods?"))],
        CutPicks=[cuts("product_category")], DrillPicks=[drills()], FollowUp=[follow()],
        Summary=[summary(s) for s in summaries])
    scripts.update(over)
    return RoleFake(**scripts)


def wire(a: Any) -> WireInvestigation:
    return WireInvestigation.model_validate(a.investigation)


def sales_titles(w: WireInvestigation) -> list[str]:
    return [f.title for f in w.findings if f.agent == "sales"]


@pytest.mark.parametrize("question", [EUROPE, GERMANY])
def test_a_narrow_sales_ask_still_gets_the_channel_split(question: str) -> None:
    a = ask(question, investigator(narrow(), docs=documents(RoleFake(RagAnswer=[rag()] * 4))))
    w = wire(a)
    minimum = w.tasks[0]
    assert minimum.agent == "sales" and minimum.round == 1
    assert minimum.note.startswith("added by the playbook rule (the standard splits")
    assert minimum.steps[0] == "by channel"
    by_channel = next(f for f in w.findings if f.title.endswith("by channel"))
    assert by_channel.checked is True and "Reseller" in [r[0] for r in by_channel.table.rows]


def test_nothing_is_measured_twice() -> None:
    p = narrow(CutPicks=[cuts("channel", "product_category", "promotion_type")])
    a = ask(EUROPE, investigator(p, docs=documents(RoleFake(RagAnswer=[rag()] * 4))))
    w = wire(a)
    titles = sales_titles(w)
    assert len(titles) == len(set(titles)), titles
    analyst = w.tasks[1]
    assert analyst.steps == ["by promotion type"]            # its two repeats were skipped
    # the model was told which cuts code measures already (Europe: no territory-group split,
    # so the minimum took the next standard cut)
    msg = p.calls("CutPicks")[0]["messages"][0]["content"]
    assert ("ALREADY MEASURED (by code; do not pick): channel, product_category, "
            "product_subcategory") in msg


def test_the_analysts_drill_chooses_among_all_round1_cuts() -> None:
    """Reseller is a mover of the minimum's channel cut, not of the analyst's own cuts: the
    analyst may still drill into it."""
    p = narrow(DrillPicks=[drills(("channel: Reseller", "product_subcategory"))])
    a = ask(EUROPE, investigator(p, docs=documents(RoleFake(RagAnswer=[rag()] * 4))))
    w = wire(a)
    assert "Total sales by product subcategory, inside Reseller" in sales_titles(w)
    offered = p.calls("DrillPicks")[0]["messages"][0]["content"]
    assert "- channel: Reseller" in offered


def test_a_failed_analyst_model_leaves_the_standard_splits() -> None:
    p = narrow(CutPicks=[RuntimeError("throttled")])
    a = ask(DEC, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(RESELLER_NOTE)] * 4))))
    w = wire(a)
    analyst = w.tasks[1]
    assert analyst.status == "skipped" and analyst.note == "Added nothing to the standard splits."
    assert analyst.steps[0] == ("no added splits (the model's picks failed; the standard splits "
                                "stand)")
    assert sales_titles(w)[:3] == ["Total sales by channel", "Total sales by product category",
                                   "Total sales by sales territory group"]
    # in the answer: the code-written answer leads with the channel line
    assert a.answer_mode == "code"
    assert "By channel: Reseller -3,416,235 (102.8% of the fall)" in a.text


def test_a_slow_analyst_model_leaves_the_standard_splits(monkeypatch) -> None:
    """The i08 shape: the analyst's model call outlives its task's time; the minimum's task,
    isolated, keeps every standard split, in the findings and in the answer."""
    monkeypatch.setenv("INVESTIGATE_TASK_SECONDS", "1")
    release = threading.Event()
    real = sales_analyst.pick_cuts

    def slow(run: Any, task: Any, options: list[str]) -> Any:
        release.wait(5)
        return real(run, task, options)
    monkeypatch.setattr(sales_analyst, "pick_cuts", slow)
    kept = "Reseller accounts for 102.8% of the fall, while Internet moved the other way."
    p = narrow(kept)
    a = ask(DEC, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(RESELLER_NOTE)] * 4))))
    release.set()
    w = wire(a)
    minimum, analyst = w.tasks[0], w.tasks[1]
    assert minimum.status == "done"
    assert analyst.status == "failed" and "did not finish within 1 s" in analyst.note
    assert sales_titles(w)[:3] == ["Total sales by channel", "Total sales by product category",
                                   "Total sales by sales territory group"]
    assert a.answer_mode == "model" and a.text.endswith(kept) and a.check["ok"] is True


def test_the_standard_plan_gets_the_minimum_too() -> None:
    bad = plan(("sales", "Explain the 63.9% fall"))
    p = narrow(Plan=[bad, bad])
    a = ask(DEC, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(RESELLER_NOTE)] * 4))))
    w = wire(a)
    assert w.plan_source == "standard"
    assert w.tasks[0].note.startswith("added by the playbook rule (the standard splits")
    assert w.tasks[0].steps == ["by channel", "by product category", "by sales territory group"]


def test_a_scope_without_a_channel_split_takes_the_next_standard_cuts() -> None:
    """Reseller sales: one channel, so no channel cut; the next three standard cuts run."""
    run = make_run(Q1, RoleFake(Plan=[plan(*STANDARD_TASKS)]))
    tasks, _, notes = planner.plan(run)
    assert tasks[0].cuts == ["product_category", "sales_territory_group", "product_subcategory"]
    assert notes[0] == ("added the standard splits (product_category, sales_territory_group, "
                        "product_subcategory) by the playbook rule")


def test_caps_hold_the_minimum_is_one_of_the_rounds_tasks() -> None:
    pb = playbook.load()
    most = pb.rules.caps.tasks_per_round - 1
    # the planner prompt says what the validator enforces: one task fewer than the round's cap
    assert re.search(rf"\b1 to {most} tasks\b", pb.prompts["planner"].text)
    six = plan(*[("documents", f"What was recorded about part {c}?") for c in "abcdef"])
    p = RoleFake(Plan=[six, plan(*STANDARD_TASKS)])
    run = make_run(DEC, p, docs=documents(None))
    tasks, source, _ = planner.plan(run)
    assert "6 tasks: at most 5" in p.calls("Plan")[1]["messages"][0]["content"]
    assert source == "planner"
    live = [t for t in tasks if t.status != "skipped"]
    assert len(live) <= pb.rules.caps.tasks_per_round
    # the minimum costs no model call: a run's calls are the plan, the analyst's two picks,
    # the follow-up and the summary, as before
    p2 = narrow("Reseller accounts for 102.8% of the fall, while Internet moved the other way.")
    ask(DEC, investigator(p2, docs=documents(RoleFake(RagAnswer=[rag(RESELLER_NOTE)] * 4))))
    assert sorted(set(p2.asked)) == ["CutPicks", "DrillPicks", "FollowUp", "Plan", "Summary"]
    assert p2.asked.count("CutPicks") == 1
