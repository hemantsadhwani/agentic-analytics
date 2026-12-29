"""The control tower's page fixtures: one JSON file per response, made by running the real records.

    python -m eval.tower_fixtures          # writes web/src/fixtures/tower/*.json

The forecasts, the sales and the percents are the sample data's (``eval/datasets/golden/
demand_review_cases.json`` holds the same rows). What people and models did with them is an example:
the verdicts, the decisions, the tickets, the times, the costs and the scores. No case has run yet.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentic_reporting.core import quality_views as quality
from agentic_reporting.core.agent_cards import CALLS_WITHOUT_STAMP
from agentic_reporting.core.agent_manifest import AgentManifest
from agentic_reporting.core.quality import PULL_REQUESTS, WITHOUT_PLANTED_FAULT
from agentic_reporting.workflows.tower import views
from agentic_reporting.workflows.tower.board import SPECIALIST_LABELS, STEP_LABELS
from agentic_reporting.workflows.tower.records import (
    PATHS,
    Case,
    ClearPart,
    Decision,
    Finding,
    ProposedAction,
    Replay,
    Review,
    RuleResult,
    Step,
    Ticket,
    Verdict,
    choose_ticket,
    open_case,
)
from agentic_reporting.workflows.tower.sighting import DataGap, RangeMiss, Sighting

FOLDER = Path(__file__).resolve().parents[1] / "web" / "src" / "fixtures" / "tower"
NOW = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)
ME = "u:asha"
JUNE, JULY, SEPTEMBER = "r-june-1", "r-july-1", "r-september-1"
RELEASE = "release-abc1234"
RULES = ("allowed_kind", "allowed_owner", "one_ticket_per_case", "daily_cap", "no_personal_data",
         "safe_text")

# The seconds each step and each specialist took in the example board, and what each specialist found.
STEP_SECONDS: dict[Step, float] = {"open": 0.4, "investigate": 24.0, "review": 25.1, "propose": 2.2,
                                   "rules": 0.1, "wait_for_person": 0.0, "act": 0.9, "close": 0.1}
SPECIALISTS = (("sales", 9.8, "Reseller units fell by 5,937."),
               ("forecast", 3.1, "Sales were below the forecast range."),
               ("documents", 6.4, "No note about June 2013 was found."),
               ("relationships", 4.7, "Nothing new was found."))


# --- cases ------------------------------------------------------------------------------------------

def miss(series: str, month: str, forecast: float, actual: float) -> RangeMiss:
    """One row of the forecast store that lies outside its range."""
    return RangeMiss(series=series, month=month, forecast=forecast, actual=actual)


def new_case(sighting: Sighting, run: str, minutes_ago: int) -> Case:
    """A case that was opened some minutes ago: my replay, or a live one when ``run`` is empty."""
    return open_case(sighting, trace_id=f"trace-{minutes_ago:04d}", release=RELEASE,
                     opened_at=NOW - timedelta(minutes=minutes_ago),
                     replay=Replay(run=run, owner=ME) if run else None)


def finding_of(case: Case) -> Finding:
    """What the investigation says. Only the case of all products in June names a clear part and its share."""
    if case.kind == "data_gap":
        return Finding(sentences=["Reseller sales for November 2013 stop on 29 November.",
                                  "The other source, Internet, runs to the end of the month."])
    if (case.series, case.month) == ("total", "2013-06"):
        return Finding(
            sentences=["Units sold fell from 14,973 in May 2013 to 9,662 in June 2013.",
                       "The Reseller channel fell by 5,937 units, more than the whole change."],
            facts=case.facts, clear_part=ClearPart(split="channel", part="Reseller", share_pct=111.8))
    numbers = {fact.name: fact.value for fact in case.facts}
    region = case.series.partition("|")[2]
    return Finding(sentences=[f"{case.title}.", f"The forecast was {numbers['forecast_units']:,.0f} units, "
                              f"and {numbers['actual_units']:,.0f} were sold."],
                   facts=case.facts, region=region)


def ticket_for(case: Case) -> ProposedAction | None:
    """The proposed ticket, for the choice that code makes."""
    choice = choose_ticket(case.kind, case.finding, case.review.verdict if case.review else None)
    if choice is None:
        return None
    ask = {"data_gap": "Please load the missing days.",
           "model_review": "Please raise this series at the next model review.",
           "sales_change": "Please check what changed with these customers."}[choice.kind]
    return ProposedAction(kind=choice.kind, owner=choice.owner, title=case.title,
                          body=f"{case.finding.sentences[-1]} {ask}", facts=case.facts,
                          model="google.gemma-3-12b-it", prompt_hash="c08d6a1f4e52")


def moved(case: Case, to: Step, verdict: Verdict = "re_evaluate") -> Case:
    """The case after every step before ``to``, with what each step leaves behind."""
    for step in PATHS[case.kind][1:]:
        if case.status == to:
            break
        left: dict[str, Any] = {}
        if case.status == "investigate":
            left["finding"] = finding_of(case)
        elif case.status == "review":
            left["review"] = Review(review_id=f"review-{case.id[2:]}", verdict=verdict, facts=case.facts)
        elif case.status == "propose":
            left["action"] = ticket_for(case)
        elif case.status == "rules":
            left["rules"] = [RuleResult(rule=rule, passed=True) for rule in RULES]
        elif case.status == "wait_for_person":
            left["decision"] = Decision(decision="approve", by=ME, at=case.opened_at + timedelta(minutes=4))
        elif case.status == "act":
            left |= {"ticket": Ticket(id="T-12", backend="builtin", url=f"/cases/{case.id}"),
                     "closed_as": "ticket_opened"}
        case = case.changed(status=step, **left)
    return case


def cases_by_step() -> dict[Step, Case]:
    """One case at every step."""
    september = moved(new_case(miss("Bikes|United Kingdom", "2013-09", 345, 204), SEPTEMBER, 300), "close")
    return {
        "open": new_case(miss("Components|France", "2013-06", 198, 7), JUNE, 1),
        "investigate": moved(new_case(miss("Components", "2013-06", 1349, 709), JUNE, 2), "investigate"),
        "review": moved(new_case(miss("Bikes|Canada", "2013-06", 491, 269), JUNE, 3), "review"),
        "propose": moved(new_case(miss("Bikes|Australia", "2013-06", 415, 295), JUNE, 4), "propose"),
        "rules": moved(new_case(miss("Accessories|Canada", "2013-06", 725, 541), JUNE, 5), "rules"),
        "wait_for_person": moved(new_case(miss("total", "2013-06", 11505, 9662), JUNE, 6),
                                 "wait_for_person", "watch"),
        "act": moved(new_case(miss("Clothing|United Kingdom", "2013-07", 300, 170), JULY, 120), "act"),
        "close": september.changed(outcome="cause_confirmed")}


def other_cases() -> dict[str, Case]:
    """The endings without a ticket, and one live case that waits for the data team."""
    quiet = moved(new_case(miss("total", "2013-07", 12236, 11041), JULY, 121), "propose", "keep")
    refused = moved(new_case(miss("Components|Central", "2013-09", 164, 56), SEPTEMBER, 301),
                    "wait_for_person")
    no = Decision(decision="reject", reason="wrong_emphasis", by=ME,
                  at=refused.opened_at + timedelta(minutes=5))
    gap = DataGap(source="Reseller", month="2013-11", last_day=date(2013, 11, 29))
    return {"no_action": quiet.changed(status="close", closed_as="no_action"),
            "rejected": refused.changed(status="close", closed_as="rejected", decision=no),
            "live_data_gap": moved(new_case(gap, "", 600), "wait_for_person")}


# --- the board --------------------------------------------------------------------------------------

def found_by(case: Case, step: Step) -> str:
    """The plain line under a finished step."""
    if step == "investigate" and case.finding:
        return case.finding.sentences[-1]
    if step == "review" and case.review:
        return f"Verdict: {case.review.verdict.replace('_', ' ')}."
    if step == "propose" and case.action:
        return f"One ticket for {case.action.owner}."
    if step == "rules" and case.rules:
        return f"{len(case.rules)} of {len(case.rules)} rules passed."
    return ""


def specialist_rows(state: views.RowState, began: datetime | None) -> list[views.BoardRow]:
    """The four specialists of the investigation. While it runs, two are done and two still work."""
    rows = []
    for place, (name, seconds, found) in enumerate(SPECIALISTS):
        mine = "done" if state == "running" and place in (1, 3) else state
        done = mine == "done"
        rows.append(views.BoardRow(step="investigate", specialist=name, label=SPECIALIST_LABELS[name],
                                   state=mine, started_at=began, seconds=seconds if done else None,
                                   found=found if done else ""))
    return rows


def board_of(case: Case) -> views.Board:
    """The live board of ``case``: done before its step, running at it, waiting after it."""
    path, rows, began = PATHS[case.kind], [], case.opened_at
    now = path.index(case.status)
    for place, step in enumerate(path):
        seconds = STEP_SECONDS[step]
        state: views.RowState = "waiting" if place > now else "running"
        if place < now or case.status == "close":
            state = "done"
        started = None if state == "waiting" else began
        rows.append(views.BoardRow(step=step, label=STEP_LABELS[step], state=state, started_at=started,
                                   seconds=seconds if state == "done" else None,
                                   found=found_by(case, step) if state == "done" else ""))
        if step == "investigate":
            rows += specialist_rows(state, started)
        began += timedelta(seconds=seconds)
    return views.Board(case_id=case.id, status=case.status, cost_usd=0.0062 if now > 1 else 0.0, rows=rows)


# --- approvals and audit ----------------------------------------------------------------------------

def waiting_action(case: Case) -> views.WaitingAction:
    """A case that waits, as the Approvals page lists it."""
    return views.WaitingAction(case_id=case.id, title=case.title, action=case.action, rules=case.rules,
                               replay=case.replay, opened_at=case.opened_at, closes_at=case.closes_at,
                               you_may_decide=True)


def audit_rows(cases: Mapping[str, Case]) -> list[views.AuditRow]:
    """The decisions about ``cases``, and one about a report."""
    rows = [views.AuditRow(at=case.decision.at, who="Asha", decision=case.decision.decision,
                           reason=case.decision.reason or "", about="case", id=case.id, title=case.title)
            for case in cases.values() if case.decision]
    ended = cases["close"]
    rows += [views.AuditRow(at=NOW - timedelta(minutes=30), who="Asha", decision="outcome",
                            reason=ended.outcome, about="case", id=ended.id, title=ended.title),
             views.AuditRow(at=NOW - timedelta(days=1), who="Ravi", decision="approve", about="report",
                            id="rep-1", title="Monthly business review")]
    return sorted(rows, key=lambda row: row.at, reverse=True)


# --- agents and quality -----------------------------------------------------------------------------

def manifest(name: str, job: str, pattern: list[str], talks_to: Mapping[str, str],
             tools: Mapping[str, str]) -> AgentManifest:
    """An example ``agent.yaml``; the real ones lie in the agents' folders."""
    return AgentManifest(
        name=name, job=job, owner="Demand planning" if name == "demand_agent" else "Sales control tower",
        pattern=pattern, models=[{"id": "google.gemma-3-12b-it", "used_for": "the words"}],
        prompts=["writer"], tools=[{"name": tool, "access": access} for tool, access in tools.items()],
        limits={"steps": 14, "cost_usd": 0.02 if name == "investigation" else "none", "seconds": 75.0},
        eval={"set": f"agentic_reporting/agents/{name}/evals/cases.json", "pass_mark": 0.9},
        talks_to=[{"who": who, "how": how} for who, how in talks_to.items()])


def agent_cards() -> quality.AgentCards:
    """Three agents: one that ran today, another team's, and one that nobody has run yet."""
    investigation = manifest(
        "investigation", "Explain why a number changed.", ["parallel workflow", "plan-and-execute"],
        {"forecast store": "mcp", "demand_agent": "a2a"}, {"forecast_vs_actual": "read"})
    demand = manifest("demand_agent", "Review one forecast that missed.", ["evaluator and repair"], {}, {})
    action = manifest("action", "Draft one ticket from the facts of a case.",
                      ["prompt chain", "evaluator and repair"], {"tickets": "mcp"}, {"open_ticket": "write"})
    ran = quality.AgentNumbers(runs=12, errors=0, p50_seconds=24.0, cost_usd=0.0412)
    reviewed = quality.AgentNumbers(runs=5, errors=1, p50_seconds=25.1, cost_usd=0.0005)
    return quality.AgentCards(release=RELEASE, agents=[
        quality.AgentCard(manifest=investigation, prompt_hashes={"writer": "9f2c41d07a3b"}, numbers=ran),
        quality.AgentCard(manifest=demand, prompt_hashes={"writer": "51be0c77d2e9"}, numbers=reviewed),
        quality.AgentCard(manifest=action, prompt_hashes={"writer": "c08d6a1f4e52"}, numbers=None)],
        calls_without_stamp=CALLS_WITHOUT_STAMP)


def quality_page() -> quality.Quality:
    """Two releases, two weeks of feedback, one note; the planted faults have not run."""
    scores = [quality.AgentScore(agent=agent, release=release, score=score, pass_mark=0.9,
                                 measured_at=NOW - timedelta(days=days))
              for agent, release, score, days in (
                  ("action", RELEASE, 0.93, 0), ("investigation", RELEASE, 0.97, 0),
                  ("investigation", "release-9f8e7d6", 0.93, 7))]
    counts = [quality.WeekCount(week=week, signal=signal, count=count)
              for week, signal, count in (("2026-12-28", "approve", 3), ("2026-12-28", "edit", 1),
                                          ("2026-12-28", "thumb_down", 2), ("2026-12-21", "thumb_up", 6))]
    note = quality.ImprovementNote(
        id="n-1", at=NOW - timedelta(days=1), agent="action",
        found="No rule says that the ticket must name the region.",
        file="agentic_reporting/agents/action/prompts/ticket.md",
        failing_test="A ticket about one region must name it.",
        fix="The prompt now asks for the region in the title.",
        pull_request=PULL_REQUESTS.format(test="found-d-0123456789ab"))
    return quality.Quality(scores=scores, feedback=counts, notes=[note], planted_faults=None,
                           without_planted_fault=WITHOUT_PLANTED_FAULT)


# --- the files --------------------------------------------------------------------------------------

def build() -> dict[str, Any]:
    """Every fixture by file name, as plain JSON values."""
    steps = cases_by_step()
    everything = {**steps, **other_cases()}
    newest = sorted(everything.values(), key=lambda case: case.opened_at, reverse=True)
    waiting = [case for case in reversed(newest) if case.status == "wait_for_person"]
    open_now = [case for case in newest if case.status != "close"]
    pages: dict[str, BaseModel | Mapping[str, BaseModel]] = {
        "replay": views.ReplayStarted(run_id=JUNE, month="2013-06"),
        "summary": views.Summary(open_cases=len(open_now), approvals_waiting=len(waiting), agents_at_work=2,
                                 cost_today_usd=0.0417),
        "cases": views.CaseList(cases=[views.summary_of(case) for case in newest]),
        "cases_by_step": steps,
        "other_cases": other_cases(),
        "boards_by_step": {step: board_of(case) for step, case in steps.items()},
        "approvals": views.Approvals(actions=[waiting_action(case) for case in waiting]),
        "audit": views.Audit(rows=audit_rows(everything)),
        "agents": agent_cards(),
        "quality": quality_page(),
        "feedback": quality.FeedbackKept(id="f-example-1")}
    return {name: _plain(page) for name, page in pages.items()}


def _plain(page: BaseModel | Mapping[str, BaseModel]) -> Any:
    if isinstance(page, BaseModel):
        return page.model_dump(mode="json")
    return {name: part.model_dump(mode="json") for name, part in page.items()}


def as_text(page: Any) -> str:
    """One fixture as it is written to its file."""
    return json.dumps(page, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    """Write every fixture."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, page in build().items():
        (FOLDER / f"{name}.json").write_text(as_text(page), encoding="utf-8", newline="\n")
        print(f"wrote {name}.json")


if __name__ == "__main__":
    main()
