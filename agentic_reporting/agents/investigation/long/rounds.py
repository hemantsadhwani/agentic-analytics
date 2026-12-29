"""The steps of a round: start, choose, test, check, save (see ``steps`` for the whole)."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation import checker
from agentic_reporting.agents.investigation.graph import attempt
from agentic_reporting.agents.investigation.long import codec, judge
from agentic_reporting.agents.investigation.long.access import narrowest
from agentic_reporting.agents.investigation.long.bench import Allowance, found_in, rounds_before, this_round
from agentic_reporting.agents.investigation.long.choose import next_tasks, place_in
from agentic_reporting.agents.investigation.long.ledger import Done
from agentic_reporting.agents.investigation.long.records import CHECKED, CHOSEN, SAVED, rank, seconds_of
from agentic_reporting.agents.investigation.long.step import (
    WRITER_CALLS,
    Step,
    before_round,
    past_cases,
    readers_so_far,
)
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Result
from agentic_reporting.data.doc_search import EVERYONE, NOBODY, readers_of

NOT_FINISHED = "Its worker stopped before it was finished."


def start(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    bench, job = step.bench, step.job

    def work() -> Done:
        version, cases = {"version": bench.shelf.keep(job.id, bench.investigator)}, bench.cases
        if cases is None:
            return Done({**version, "similar": []})
        spent = cases.embedding_usd()
        similar = cases.similar(job.question, job.scope.metric, step.groups)
        return Done({**version, "similar": [case.id for case in similar]}, cases.embedding_usd() - spent)

    step.once("start", work)
    bench.records.advance(job, rank(1), status="running", round=1, doing="choose")
    return {"go": "on", "round": 1}


def _left(step: Step, usd: float, calls: int) -> Allowance:
    """What the rounds may still spend: the writer's share is kept back."""
    return Allowance(step.job.usd - step.bench.rules.writer_usd - usd,
                     step.job.model_calls - WRITER_CALLS - calls)


def choose(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    def work() -> Done:
        rounds, before = rounds_before(step.bench, step.job, number), before_round(step, number)
        run = step.run(rounds, _left(step, before["spent"], before["calls"]))
        cases = past_cases(step) if number == 1 else []
        chosen = next_tasks(run, found_in(rounds), number, [case.place for case in cases])
        tested = [case for case in cases if place_in(chosen.tasks, case.place)]
        minimum = {"task": run.minimum_task, "cuts": run.minimum_cuts, "kept": run.kept_cuts}
        return Done({"tasks": [codec.task_to(task) for task in chosen.tasks], "source": chosen.source,
                     "notes": chosen.notes, "minimum": minimum if number == 1 else {},
                     "readers": narrowest([EVERYONE], *(case.readers for case in tested))},
                    run.meter.cost_usd, run.meter.calls)

    out = step.once(f"choose.{number}", work)
    waiting = [task["id"] for task in out["tasks"] if task["status"] == "queued"]
    step.bench.records.advance(step.job, rank(number, CHOSEN), status="running", round=number,
                               doing="test" if waiting else "write",
                               readers=readers_so_far(step, out["readers"]))
    return {"go": "test" if waiting else "write", "tasks": waiting}


def test(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    task_id = event["task"]

    def work() -> Done:
        before, chosen = before_round(step, number), this_round(step.bench, step.job, number)
        choosing = step.bench.ledger.read(step.job, f"choose.{number}")
        assert choosing is not None                       # ``this_round`` just read it
        left = _left(step, before["spent"] + choosing.usd, before["calls"] + choosing.calls)
        share = Allowance(left.usd / len(chosen.tasks), max(1, left.calls // len(chosen.tasks))
                          if left.calls > 0 else 0)
        run = step.run([*rounds_before(step.bench, step.job, number), chosen], share)
        task = run.board.tasks[task_id]
        result = attempt(run, task)
        result.steps = list(task.steps)
        return Done({"result": codec.result_to(result), "readers": _readers_of(run, result)},
                    run.meter.cost_usd, run.meter.calls)

    step.once(f"test.{number}.{task_id}", work)
    return {"go": "on"}


def _readers_of(run: Run, result: Result) -> list[str]:
    """Who may read every document this result names, looked up while the document is at hand. One that
    is not there any more is nobody's: what cannot be looked up is never open."""
    chunks = {chunk.id: chunk for chunk in run.docs.chunks} if run.docs is not None else {}
    named = {source.id for found in result.found for source in found.wire.sources}
    return narrowest([EVERYONE], *(readers_of(chunks[name]) if name in chunks else [NOBODY]
                                   for name in named))


def check(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    def work() -> Done:
        chosen = this_round(step.bench, step.job, number)
        run = step.run([*rounds_before(step.bench, step.job, number), chosen], Allowance(0.0, 0))
        brought = [_brought(step, number, task.id) for task in chosen.tasks if task.status == "queued"]
        results = [result for result, _ in brought]
        for found in (found for result in results for found in result.found):
            checker.check_finding(found, run)
        return Done({"results": [codec.result_to(result) for result in results],
                     "readers": narrowest([EVERYONE], *(readers for _, readers in brought))})

    out = step.once(f"check.{number}", work)
    step.bench.records.advance(step.job, rank(number, CHECKED), readers=readers_so_far(step, out["readers"]))
    return {"go": "on"}


def _brought(step: Step, number: int, task_id: str) -> tuple[Result, list[str]]:
    """What a task brought and who may read it; a failed result when its worker never finished."""
    kept = step.bench.ledger.read(step.job, f"test.{number}.{task_id}")
    if kept is None:
        return Result(task_id, "failed", note=NOT_FINISHED, unfinished=True), [EVERYONE]
    return codec.result_from(kept.out["result"]), kept.out["readers"]


def save(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    """Look at everything found so far, and say whether another round is worth it."""
    def work() -> Done:
        before = before_round(step, number)
        rounds = rounds_before(step.bench, step.job, number + 1)
        run, found = step.run(rounds, Allowance(0.0, 0)), found_in(rounds)
        usd, calls = _spent_in(step, number)
        known = set(before["news"])
        news = known | judge.news_in(run, found)
        out = {"news": sorted(news), "new": sorted(news - known),
               "stale": 0 if news - known else before["stale"] + 1,
               "spent": before["spent"] + usd, "calls": before["calls"] + calls}
        why = "goal" if judge.goal_reached(run, found) else _enough(step, number, out)
        return Done({**out, "why": judge.why_no_part_leads(run) or why})

    out = step.once(f"save.{number}", work)
    step.bench.records.advance(step.job, rank(number, SAVED), round=number,
                               doing="write" if out["why"] else "choose", spent_usd=out["spent"],
                               model_calls=out["calls"])
    return {"go": "write"} if out["why"] else {"go": "again", "round": number + 1}


def _spent_in(step: Step, number: int) -> tuple[float, int]:
    names = [f"choose.{number}", *(f"test.{number}.{task.id}"
                                   for task in this_round(step.bench, step.job, number).tasks)]
    kept = [done for name in names if (done := step.bench.ledger.read(step.job, name)) is not None]
    return sum(done.usd for done in kept), sum(done.calls for done in kept)


def _enough(step: Step, number: int, out: dict[str, Any]) -> str:
    """Why the rounds end here although the goal was not reached; "" to go on."""
    bench, left = step.bench, _left(step, out["spent"], out["calls"])
    if left.usd <= 0 or left.calls <= 0 or not bench.day_is_open():
        return "budget"
    if out["stale"] >= bench.rules.stale_rounds:
        return "nothing_new"
    if number >= bench.rules.max_rounds:
        return "rounds"
    if bench.clock() - seconds_of(step.job.asked_at) >= bench.rules.running_hours * 3600:
        return "time"
    return ""
