"""The steps after the last round: write, ask, finish, and what happens when a job fails (see
``steps`` for the whole)."""

from __future__ import annotations

import logging
from typing import Any

from agentic_reporting.doc_search import readers_of
from agentic_reporting.investigate import writer
from agentic_reporting.investigate.checker import KnownFacts, check_text, summary_of
from agentic_reporting.investigate.dims import by_name
from agentic_reporting.investigate.lines import direction
from agentic_reporting.investigate.run import Run
from agentic_reporting.investigate.tasks import Found
from agentic_reporting.long_investigation import judge
from agentic_reporting.long_investigation.access import narrowest
from agentic_reporting.long_investigation.bench import Allowance, Bench, rounds_before
from agentic_reporting.long_investigation.cases import Case, Place
from agentic_reporting.long_investigation.choose import was_tested
from agentic_reporting.long_investigation.ledger import Done
from agentic_reporting.long_investigation.records import Job, iso, seconds_of
from agentic_reporting.long_investigation.rules import wait_days
from agentic_reporting.long_investigation.step import (
    WRITER_CALLS,
    CheckFailed,
    Step,
    before_round,
    past_cases,
)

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
    step.bench.records.advance(step.job, (number, 3), doing="ask", spent_usd=out["investigation"]["cost_usd"],
                               model_calls=out["investigation"]["model_calls"], rounds_ended=out["why"])
    return {"go": "wait"}


def _answer(step: Step, run: Run, before: dict[str, Any]) -> dict[str, Any]:
    found = run.board.findings()
    written = writer.write(run, found)
    past = [case for case in past_cases(step) if was_tested(run, case.place)
            and judge.holds(run, found, case.place) is not None]
    similar = [{"id": case.id, "holds": judge.holds(run, found, case.place)} for case in past]
    # missing data can look like a place: then nothing may be remembered from it
    place = None if run.material_gaps() else judge.place_of(run, found)
    run.board.status = "partial" if run.board.unfinished else "done"
    wire = run.board.wire(run.meter).model_copy(update={
        "cost_usd": round(before["spent"] + run.meter.cost_usd, 6),
        "model_calls": before["calls"] + run.meter.calls,
        "ms": int(1000 * (step.bench.clock() - seconds_of(step.job.asked_at)))})
    where = [f"The clearest part of the change: {place.words()}."] if place else []
    return {"text": " ".join([written.text, *where, *_past_case_lines(past, similar)]),
            "answer_mode": written.answer_mode, "check": _check(run, found, written), "similar": similar,
            "place": place.model_dump() if place else None, "direction": direction(run.total.change),
            "readers": narrowest(step.job.readers, *_cited_readers(run, found),
                                 *(case.readers for case in past)),
            "data_as_of": run.anchor, "investigation": wire.model_dump()}


def _check(run: Run, found: list[Found], written: writer.Written) -> dict[str, Any]:
    """The writer's own check of its text. The number check also reads the words of a data note's
    title ("... on one or two days a month"), which the answer quotes. So an answer that failed is
    checked again with the exact titles this run cites left out, and with nothing else left out."""
    if written.check.get("ok"):
        return written.check
    text = written.text
    for source in [source for one in found for source in one.wire.sources]:
        if source.id.startswith("data_note:"):
            text = text.replace(f'"{source.title.split(", ", 1)[-1]}"', "a data note")
    if text == written.text:
        return written.check
    lines, _ = writer.build_lines(run, found)
    known = KnownFacts(lines.facts, writer._years(run, lines), sorted(lines.names))
    return summary_of(*check_text(text, known, run, lines=lines))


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


def _cited_readers(run: Run, found: list[Found]) -> list[list[str]]:
    """The readers of each document the answer rests on."""
    chunks = {chunk.id: chunk for chunk in run.docs.chunks} if run.docs is not None else {}
    cited = {source.id for one in found for source in one.wire.sources}
    return [readers_of(chunks[chunk_id]) for chunk_id in sorted(cited & set(chunks))]


# --- the approver -----------------------------------------------------------------------------------

def ask(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    """Leave the answer and the token where the approver's click finds them. A decision or a cancel
    that came before the token did is answered at once: it found nothing to wake."""
    bench, job = step.bench, step.job
    bench.records.wait(job, event["token"], iso(bench.clock() + wait_days() * 86400))
    if bench.records.said(job) is not None:
        bench.states.answer(event["token"], job)
    return {"go": "wait"}


def finish(step: Step, number: int, event: dict[str, Any]) -> dict[str, Any]:
    """Do what the approver said. The past case is saved before the status says "approved", so a
    worker that dies in between leaves work the next one repeats."""
    records, job = step.bench.records, step.job
    said = records.said(job)
    if said is None and event.get("expired"):
        said = records.say(job, "expired")
    if said is None:
        raise RuntimeError("woken, but nobody decided")
    if said["what"] == "approve":
        _keep_case(step, seconds_of(said["at"]))
        records.end(job, "approved")
    elif said["what"] == "reject":
        records.end(job, "rejected", said["note"])
    else:
        records.end(job, "expired", f"Nobody decided within {wait_days()} days.")
    return {"go": "stop"}


def _keep_case(step: Step, approved_at: float) -> None:
    """An approved investigation that found a place becomes a past case. No figure goes in."""
    answer, job, cases = step.kept("write"), step.job, step.bench.cases
    if cases is None or answer["place"] is None:
        return
    cases.save(Case(
        id=job.id, owner=job.owner, question=job.question, metric=job.scope.metric,
        metric_label=job.scope.metric_label,
        filters=[f"{f.label} = {', '.join(f.values)}" for f in job.scope.filters],
        periods=[job.periods.a.label, job.periods.b.label], direction=answer["direction"],
        place=Place.model_validate(answer["place"]), readers=answer["readers"],
        found_at=iso(approved_at),
        expires_at=iso(approved_at + step.bench.rules.case_days * 86400)))


def fail(bench: Bench, job: Job, event: dict[str, Any]) -> str:
    """The state machine gave up on a step. It then ends as failed, which rings the alarm."""
    error = str((event.get("error") or {}).get("Error", "unknown"))[:80]
    LOG.error("long investigation %s failed: %s", job.id, error)
    bench.records.end(job, "failed", FAILED)
    return "stop"
