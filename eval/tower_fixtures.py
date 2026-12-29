"""The control tower's page fixtures: one JSON file per response, made by running the real records.

    python -m eval.tower_fixtures          # writes web/src/fixtures/tower/*.json

The forecasts and the sales are the sample data's (``eval/datasets/golden/demand_review_cases.json`` holds the
same rows). The findings, the verdicts, the tickets and the lines on the boards come from an offline run with
scripted models (``eval/tower_run_record.py``). The decisions, the times, the costs, the hashes and the
scores are examples. Nothing here comes from a run on real models.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentic_reporting.agents.action.facts import facts_of_case
from agentic_reporting.agents.action.propose import propose
from agentic_reporting.agents.action.ticket_opening import JIRA_IS_FULL
from agentic_reporting.core import prompts
from agentic_reporting.core import quality_views as quality
from agentic_reporting.core.agent_cards import CALLS_WITHOUT_STAMP
from agentic_reporting.core.agent_manifest import AgentManifest, all_manifests
from agentic_reporting.core.quality import PULL_REQUESTS, WITHOUT_PLANTED_FAULT
from agentic_reporting.workflows.tower import store, views
from agentic_reporting.workflows.tower.board import Row, Rows, board_of
from agentic_reporting.workflows.tower.records import (
    PATHS,
    Case,
    Decision,
    ProposedAction,
    Replay,
    Review,
    RuleResult,
    Step,
    Ticket,
    choose_ticket,
    open_case,
)
from agentic_reporting.workflows.tower.sighting import DataGap, RangeMiss, Sighting
from agentic_reporting.workflows.tower.steps import NOT_OPENED
from eval import tower_run_record
from eval.action_eval import SilentWriter

FOLDER = Path(__file__).resolve().parents[1] / "web" / "src" / "fixtures" / "tower"
NOW = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)
ME = "u:asha"
JUNE, JULY, SEPTEMBER = "r-june-1", "r-july-1", "r-september-1"
RELEASE, MODEL = "release-abc1234", "google.gemma-3-12b-it"
REAL_MANIFESTS = {manifest.name: manifest for manifest in all_manifests()}
RULES = ("allowed_kind", "allowed_owner", "one_ticket_per_case", "daily_cap", "no_personal_data",
         "safe_text")

# The seconds and the dollars of each step and each specialist in the example boards.
STEP_SECONDS: dict[Step, float] = {"open": 0.4, "investigate": 24.0, "review": 25.1, "propose": 2.2,
                                   "rules": 0.1, "wait_for_person": 0.0, "act": 0.9}
STEP_USD: dict[Step, float] = {"investigate": 0.0055, "review": 0.0004, "propose": 0.0003}
SPECIALIST_SECONDS = {"sales": 9.8, "forecast": 3.1, "documents": 6.4}
STILL_AT_WORK = ("sales", "documents")          # while the example board investigates
SAID = tower_run_record.kept()


# --- cases ------------------------------------------------------------------------------------------

def miss(series: str, month: str, forecast: float, actual: float) -> RangeMiss:
    """One row of the forecast store that lies outside its range."""
    return RangeMiss(series=series, month=month, forecast=forecast, actual=actual)


def new_case(sighting: Sighting, run: str, minutes_ago: int) -> Case:
    """A case that was opened some minutes ago: my replay, or a live one when ``run`` is empty. The cases of
    one run opened at the same time."""
    return open_case(sighting, trace_id=f"trace-{minutes_ago:04d}", release=RELEASE,
                     opened_at=NOW - timedelta(minutes=minutes_ago),
                     replay=Replay(run=run, owner=ME) if run else None)


def june(series: str, forecast: float, actual: float) -> Case:
    """One case of the replay of June, which was pressed six minutes ago."""
    return new_case(miss(series, "2013-06", forecast, actual), JUNE, 6)


def july(series: str, forecast: float, actual: float) -> Case:
    """One case of the replay of July, which was pressed two hours ago."""
    return new_case(miss(series, "2013-07", forecast, actual), JULY, 120)


def said_of(case: Case) -> tower_run_record.Said:
    """What the offline run said about the same series and month."""
    return SAID[tower_run_record.name_of(case)]


def review_of(case: Case) -> Review:
    """The demand agent's verdict in the offline run."""
    said = said_of(case)
    return Review(review_id=f"review-{case.id[2:]}", verdict=said.verdict, facts=said.review_facts)


def ticket_of(case: Case) -> ProposedAction:
    """The ticket of the offline run, for the choice that code makes."""
    choice = choose_ticket(case.kind, case.finding, case.review.verdict if case.review else None)
    said = said_of(case)
    return ProposedAction(**choice.model_dump(), title=said.ticket_title, body=said.ticket_body,
                          facts=facts_of_case(case), model=MODEL, prompt_hash=example_hash("ticket"))


def moved(case: Case, to: Step) -> Case:
    """The case after every step before ``to``, with what each step leaves behind."""
    for step in PATHS[case.kind][1:]:
        if case.status == to:
            break
        left: dict[str, Any] = {}
        if case.status == "investigate":
            left["finding"] = said_of(case).finding
        elif case.status == "review":
            left["review"] = review_of(case)
        elif case.status == "propose":
            left["action"] = ticket_of(case)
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
        "open": june("Components|France", 198, 7),
        "investigate": moved(june("Components", 1349, 709), "investigate"),
        "review": moved(june("Bikes|Canada", 491, 269), "review"),
        "propose": moved(july("Components|United Kingdom", 147, 39), "propose"),
        "rules": moved(june("Accessories|Canada", 725, 541), "rules"),
        "wait_for_person": moved(june("total", 11505, 9662), "wait_for_person"),
        "act": moved(july("Clothing|United Kingdom", 300, 170), "act"),
        "close": september.changed(outcome="cause_confirmed")}


def other_cases() -> dict[str, Case]:
    """What the page must also show: the endings without a ticket, a live case, a draft that was not used, a
    kept yes whose ticket could not be opened, and a ticket that is not in Jira."""
    quiet = moved(july("total", 12236, 11041), "propose")
    refused = moved(new_case(miss("Components|Central", "2013-09", 164, 56), SEPTEMBER, 300),
                    "wait_for_person")
    no = Decision(decision="reject", reason="wrong_emphasis", by=ME,
                  at=refused.opened_at + timedelta(minutes=5))
    not_in_jira = JIRA_IS_FULL.format(limit=20)
    gap = DataGap(source="Reseller", month="2013-11", last_day=date(2013, 11, 29))
    noted = moved(new_case(miss("Bikes|United Kingdom", "2013-09", 345, 204), "r-september-2", 1500), "close")
    return {"no_action": quiet.changed(status="close", closed_as="no_action"),
            "rejected": refused.changed(status="close", closed_as="rejected", decision=no),
            "live_data_gap": moved(new_case(gap, "", 600), "wait_for_person"),
            "draft_refused": draft_refused(),
            "yes_kept": moved(new_case(miss("Components|Central", "2013-09", 164, 56), "r-september-2", 1500),
                              "act"),
            "ticket_note": noted.changed(ticket={**noted.ticket.model_dump(), "note": not_in_jira})}


def draft_refused() -> Case:
    """A case whose model gave no usable reply, so code wrote the ticket, as ``propose`` does it."""
    case = moved(july("Accessories|United Kingdom", 454, 341), "wait_for_person")
    by_code = propose(case, SilentWriter()).action
    stamp = {"model": MODEL, "prompt_hash": example_hash("ticket")}
    return case.changed(action=by_code.model_copy(update=stamp))


# --- the board --------------------------------------------------------------------------------------

def rows_of(case: Case, failed: str = "") -> Rows:
    """The stored rows of ``case``: done before its step, running at it. ``failed`` is what the last row says
    when its step broke."""
    path, rows, began = PATHS[case.kind], {}, case.opened_at
    for step in path[:path.index(case.status) + 1]:
        here = step == case.status
        if step == "close" or (case.status == "close" and not _was_reached(case, step)):
            continue
        rows[step] = Row(state="failed" if here and failed else "running" if here else "done",
                         started_at=began, seconds=None if here and not failed else STEP_SECONDS[step],
                         found=failed if here else line_of(case, step),
                         cost_usd=0.0 if here else STEP_USD.get(step, 0.0))
        if step == "investigate":
            rows |= specialist_rows(case, began, at_work=here)
        began += timedelta(seconds=STEP_SECONDS[step])
    return rows


def _was_reached(case: Case, step: Step) -> bool:
    """Whether a closed case did ``step`` before it ended."""
    needs = {"rules": case.action, "wait_for_person": case.action, "act": case.ticket}
    return step not in needs or needs[step] is not None


def line_of(case: Case, step: Step) -> str:
    """The line under a finished step. No ticket is opened in the offline run, so ``act`` is written here."""
    if step == "act" and case.ticket:
        return f"Ticket {case.ticket.id} is open."
    return said_of(case).found.get(step, "")


def specialist_rows(case: Case, began: datetime, at_work: bool) -> Rows:
    """The specialists that the offline run asked. The others get their line from the board."""
    rows = {}
    for name, seconds in SPECIALIST_SECONDS.items():
        found = said_of(case).found.get(f"investigate/{name}")
        if at_work and name in STILL_AT_WORK:
            rows[f"investigate/{name}"] = Row(started_at=began)
        elif found:
            rows[f"investigate/{name}"] = Row(state="done", started_at=began, seconds=seconds, found=found)
    return rows


# --- approvals and audit ----------------------------------------------------------------------------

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

def example_hash(name: str) -> str:
    """A hash that looks like a real one and does not change with the file."""
    return prompts.short_hash(name.encode())


def card(name: str, numbers: quality.AgentNumbers | None, **shown: Any) -> quality.AgentCard:
    """An example card with the manifest fields in ``shown``. Its prompts and skills are the real ones."""
    real = REAL_MANIFESTS[name]
    manifest = AgentManifest(
        name=name, owner="Demand planning" if name == "demand_agent" else "Sales control tower",
        models=[{"id": MODEL, "used_for": "the words"}], prompts=real.prompts, skills=real.skills,
        limits={"steps": 14, "cost_usd": 0.02 if name == "investigation" else "none", "seconds": 75.0},
        eval={"set": f"agentic_reporting/agents/{name}/evals/cases.json", "pass_mark": 0.9}, **shown)
    return quality.AgentCard(manifest=manifest, numbers=numbers,
                             prompt_hashes={prompt: example_hash(prompt) for prompt in real.prompts},
                             skill_hashes={skill: example_hash(skill) for skill in real.skills})


def agent_cards() -> quality.AgentCards:
    """Three agents: one that ran today, another team's, and one that nobody has run yet."""
    ran = quality.AgentNumbers(runs=12, errors=0, p50_seconds=24.0, cost_usd=0.0412)
    reviewed = quality.AgentNumbers(runs=5, errors=1, p50_seconds=25.1, cost_usd=0.0005)
    return quality.AgentCards(release=RELEASE, calls_without_stamp=CALLS_WITHOUT_STAMP, agents=[
        card("investigation", ran, job="Explain why a number changed.",
             pattern=["parallel workflow", "plan-and-execute"],
             tools=[{"name": "forecast_vs_actual", "access": "read"}],
             talks_to=[{"who": "forecast store", "how": "mcp"}, {"who": "demand_agent", "how": "a2a"}]),
        card("demand_agent", reviewed, job="Review one forecast that missed.",
             pattern=["evaluator and repair"], tools=[], talks_to=[]),
        card("action", None, job="Draft one ticket from the facts of a case.",
             pattern=["prompt chain", "evaluator and repair"],
             tools=[{"name": "open_ticket", "access": "write"}],
             talks_to=[{"who": "tickets", "how": "mcp"}])])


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
    others = other_cases()
    everything = {**steps, **others}
    newest = sorted(everything.values(), key=store.newest_and_biggest, reverse=True)
    undecided = [case for case in newest if case.status == "wait_for_person"]
    waiting = sorted([*undecided, others["yes_kept"]], key=lambda case: case.opened_at)
    open_now = [case for case in newest if case.status != "close"]
    pages: dict[str, BaseModel | Mapping[str, BaseModel]] = {
        "replay": views.ReplayStarted(run_id=JUNE, month="2013-06"),
        "summary": views.Summary(open_cases=len(open_now), approvals_waiting=len(undecided), agents_at_work=2,
                                 cost_today_usd=0.0417),
        "cases": views.CaseList(cases=[views.summary_of(case) for case in newest]),
        "cases_by_step": steps,
        "other_cases": others,
        "boards_by_step": {step: board_of(case, rows_of(case)) for step, case in steps.items()},
        "other_boards": {name: board_of(case, rows_of(case, NOT_OPENED if name == "yes_kept" else ""))
                         for name, case in others.items()},
        "approvals": views.Approvals(actions=[views.waiting_action(case, True) for case in waiting]),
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
