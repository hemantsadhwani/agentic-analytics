"""The steps after the last round: write, keep, and what happens when a job fails (see ``steps`` for the
whole)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.investigation import writer
from agentic_reporting.agents.investigation.checker import KnownFacts, check_text, summary_of
from agentic_reporting.agents.investigation.dims import by_name
from agentic_reporting.agents.investigation.lines import day, direction
from agentic_reporting.agents.investigation.long import judge
from agentic_reporting.agents.investigation.long.access import narrowest
from agentic_reporting.agents.investigation.long.bench import Allowance, Bench, rounds_before
from agentic_reporting.agents.investigation.long.cases import Case, Place
from agentic_reporting.agents.investigation.long.choose import place_in
from agentic_reporting.agents.investigation.long.forget import is_forgotten
from agentic_reporting.agents.investigation.long.ledger import Done
from agentic_reporting.agents.investigation.long.records import WRITTEN, Job, iso, rank, seconds_of
from agentic_reporting.agents.investigation.long.step import (
    WRITER_CALLS,
    CheckFailed,
    Step,
    before_round,
    past_cases,
    readers_so_far,
)
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found

LOG = logging.getLogger(__name__)
FAILED = "A step failed several times, so the investigation was stopped. Nothing of it was sent."


def write(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    def work() -> Done:
        nothing_left = not step.kept(f"choose.{number}")["tasks"]
        done = number - 1 if nothing_left else number
        before = before_round(step, done + 1)
        run = step.run(rounds_before(step.bench, step.job, done + 1),
                       Allowance(step.job.usd - before["spent"], WRITER_CALLS))
        out = _answer(step, run, before)
        out["why"] = "nothing_left" if nothing_left else before["why"]
        return Done(out, run.meter.cost_usd, run.meter.calls)

    out = step.once("write", work)
    if not out["check"].get("ok"):
        LOG.warning("long investigation %s: the answer did not pass its checks: %s", step.job.id,
                    out["check"].get("problems"))
        raise CheckFailed("the written answer did not pass its checks")
    return {"go": _done(step, number, out)}


def _done(step: Step, number: int, out: dict[str, Any]) -> str:
    """The answer stands and the job is over. An answer that found a place owes a past case: that is
    written down first, so whoever stops in between, the case is still owed (``keep``)."""
    records, job, spent = step.bench.records, step.job, out["investigation"]
    records.advance(job, rank(number, WRITTEN), readers=readers_so_far(step, out["readers"]),
                    spent_usd=spent["cost_usd"], model_calls=spent["model_calls"], rounds_ended=out["why"])
    if records.told_to_stop(job):
        records.end(job, "cancelled", "You stopped it.")
        return "stop"
    if step.bench.cases is not None and out["place"] is not None:
        records.owe_case(job)
    records.end(job, "done")
    return "keep" if records.case_is_due(job) else "stop"


def _answer(step: Step, run: Run, before: dict[str, Any]) -> dict[str, Any]:
    found = run.board.findings()
    written = writer.write(run, judge.worth_telling(run, found))
    past = [case for case in past_cases(step) if place_in(run.board.tasks.values(), case.place)
            and judge.holds(run, found, case.place) is not None]
    similar = [{"id": case.id, "holds": judge.holds(run, found, case.place)} for case in past]
    # missing data can look like a place: then nothing may be remembered from it
    place = None if run.material_gaps() else judge.place_of(run, found)
    text = " ".join([written.text, *_made_on(run, found), *_where(run, place),
                     *_past_case_lines(past, similar)])
    names = [name for case in past for name in _names_in(case.place)] + (_names_in(place) if place else [])
    run.board.status = "partial" if run.board.unfinished else "done"
    wire = run.board.wire(run.meter).model_copy(update={
        "cost_usd": round(before["spent"] + run.meter.cost_usd, 6),
        "model_calls": before["calls"] + run.meter.calls,
        "ms": int(1000 * (step.bench.clock() - seconds_of(step.job.asked_at)))})
    whole = _Whole(text, names, _years_in(run.anchor))
    return {"text": text, "answer_mode": written.answer_mode, "similar": similar,
            "check": _check(run, found, written, whole),
            "place": place.model_dump() if place else None, "direction": direction(run.total.change),
            "readers": narrowest(step.job.readers, readers_so_far(step), *(case.readers for case in past)),
            "data_as_of": run.anchor, "investigation": wire.model_dump()}


# --- the sentences code adds ----------------------------------------------------------------------------

def _made_on(run: Run, found: list[Found]) -> list[str]:
    """On which data it was made: the answer may be read days later, when there is more.
    The day it was asked is on the page, not here: it is no fact of the data."""
    out = [f"Made on data complete to {day(run.anchor)}."] if run.anchor else []
    if any(f.wire.agent == "relationships" and f.wire.status == "ok" for f in found):
        out.append("What belongs to what is as the knowledge graph said when it was asked: "
                   "the graph has no version to hold on to.")
    return out


def _where(run: Run, place: Place | None) -> list[str]:
    if place is not None:
        return [f"The clearest part of the change: {place.words()}."]
    if run.material_gaps() or not run.total.change:
        return []                                   # the gap, or that nothing changed, is said already
    return ["No part that was measured explains the change by itself."]


def _past_case_lines(past: list[Case], similar: list[dict[str, Any]]) -> list[str]:
    """One sentence, by code, for each similar case that was used. It names a part only when
    today's own numbers name it too, and it never holds a figure of the old case."""
    out = []
    for case, used in zip(past, similar, strict=True):
        if used["holds"]:
            out.append(f"A similar past case pointed at {case.place.part} too: it was tested first, "
                       "and today's numbers say the same.")
        else:
            out.append(f"A similar past case pointed at one part by {by_name(case.place.cut).label}: "
                       "it was tested first, and today's numbers do not say the same.")
    return out


# --- the check of the whole text --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Whole:
    """The whole text as a person reads it, with the names and the years in the sentences code added."""
    text: str
    names: list[str]
    years: set[int]


def _years_in(date: str | None) -> set[int]:
    return {int(date[:4])} if date else set()


def _names_in(place: Place) -> list[str]:
    return [name for name in (place.part, place.within_part) if name]


def _check(run: Run, found: list[Found], written: writer.Written, whole: _Whole) -> dict[str, Any]:
    """The writer's own check, on the whole text: the sentences code added are read too. The number
    check also reads the words of a data note's title ("... on one or two days a month"), which the
    answer quotes. So a text that failed is checked again with the exact titles this run cites left
    out, and with nothing else left out."""
    lines, _ = writer.build_lines(run, found)
    known = KnownFacts(lines.facts, sorted(whole.years.union(writer._years(run, lines))),
                       sorted({*lines.names, *whole.names}))
    if written.check.get("ok"):
        check = summary_of(*check_text(whole.text, known, run, lines=lines))
        if check["ok"]:
            return check
    text = whole.text
    for source in [source for one in found for source in one.wire.sources]:
        if source.id.startswith("data_note:"):
            text = text.replace(f'"{source.title.split(", ", 1)[-1]}"', "a data note")
    if text == whole.text:
        return check if written.check.get("ok") else written.check
    return summary_of(*check_text(text, known, run, lines=lines))


# --- after the answer ---------------------------------------------------------------------------------

def keep(bench: Bench, job: Job) -> str:
    """Keep the past case a finished job owes. The answer stands, whatever happens here. Nothing is kept
    for a person who said "forget everything" after the job was asked; that is looked at again after the
    case was saved, because it may be said just then."""
    progress, written = bench.records.progress(job), bench.ledger.read(job, "write")
    if (bench.records.case_is_due(job) and progress["status"] == "done" and bench.cases is not None
            and written is not None):
        if not is_forgotten(bench.records.store, job.owner, job.asked_at):
            bench.cases.save(_case_of(bench, job, written.out, seconds_of(progress["ended_at"])))
        if is_forgotten(bench.records.store, job.owner, job.asked_at):
            bench.cases.delete_own(job.id, job.owner)
    bench.records.case_settled(job)
    return "stop"


def _case_of(bench: Bench, job: Job, answer: dict[str, Any], found_at: float) -> Case:
    """The place of a finished answer as a past case. No figure goes in."""
    return Case(
        id=job.id, owner=job.owner, question=job.question, metric=job.scope.metric,
        metric_label=job.scope.metric_label,
        filters=[f"{f.label} = {', '.join(f.values)}" for f in job.scope.filters],
        periods=[job.periods.a.label, job.periods.b.label], direction=answer["direction"],
        place=Place.model_validate(answer["place"]), readers=answer["readers"],
        found_at=iso(found_at), expires_at=iso(found_at + bench.rules.case_days * 86400))


def fail(bench: Bench, job: Job, event: dict[str, Any]) -> str:
    """The state machine gave up on a step. It then ends as failed, which rings the alarm. A job whose
    answer already stands keeps it (``records.advance``)."""
    error = str((event.get("error") or {}).get("Error", "unknown"))[:80]
    LOG.error("long investigation %s failed: %s", job.id, error)
    bench.records.end(job, "failed", FAILED)
    return "stop"
