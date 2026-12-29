"""The planted-fault proof of the improvement team (ADR-0058): how many faults does it find and repair?

    python -m eval.improvement_proof --fake                 # offline, scripted model, $0
    python -m eval.improvement_proof --max-usd 1.00         # the real run: once, on Bedrock

For each of the 20 faults, in a scratch copy of the prompts, specs and case sets:

1. run the fault's symptom cases on the good files; plant the fault; run them again;
2. each case that broke becomes one feedback record, as the product would log it;
3. the team works: collect, group, diagnose, write a test, fix, gate;
4. code scores: **found** (a diagnosis names the right agent and the right file), **fixed** (the gate
   passed, every broken case passes again, and nothing else broke), **bad fix** (the gate passed, but
   the fault is still there or something else broke).

The marks were written into the ADR before anything ran: found at least 14, fixed at least 10, bad
fixes at most 1. ``--fake`` proves that the parts work together; its numbers say nothing about a model.

The real run needs a clean commit. It keeps each reply once (``$REPLY_STORE``), so an interrupted run
goes on without paying twice, and it stops at ``--max-usd``. It writes ``eval/results/improvement_proof.json``
and the ``proof`` part of ``agentic_reporting/agents/improvement/results.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from agentic_reporting.agents.improvement import note
from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA, Models
from agentic_reporting.agents.improvement.collect import FOLDER as FEEDBACK
from agentic_reporting.agents.improvement.collect import collect
from agentic_reporting.agents.improvement.diagnose import Evidence, Stamp, diagnose
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.gate import Gate
from agentic_reporting.agents.improvement.group import group, name_group
from agentic_reporting.agents.improvement.records import Diagnosis, Note
from agentic_reporting.agents.improvement.repair import Workshop, repair
from agentic_reporting.agents.improvement.run_cases import Outcome, Runner
from agentic_reporting.core import ops, prompts
from agentic_reporting.core.blobs import LocalBlobs
from agentic_reporting.core.feedback_record import Feedback, Prompt, Subject
from agentic_reporting.core.recorded_replies import RecordedReplies, open_recordings
from agentic_reporting.core.store.memory import MemoryStore
from eval.improvement_faults import HASH, Fault, list_hash, load_faults, plant, scratch_copy
from eval.improvement_script import ScriptedModel
from eval.sealed_run import NotAllowed, clean_commit

DB = prompts.ROOT / "samples" / "adventureworks.sqlite"
RESULT = prompts.ROOT / "eval" / "results" / "improvement_proof.json"
NEEDED = {"found": 14, "fixed": 10, "bad_fixes": 1}
RUN_AT = datetime(2026, 12, 29, tzinfo=UTC)          # one fixed time, so a repeated run asks the same words
RELEASE = "proof"


class OverBudget(Exception):
    """The run reached ``--max-usd``: no further model call."""


class Metered:
    """A provider that adds up what its calls cost and stops at a limit. All of them share one ``spent``."""

    def __init__(self, provider: object, spent: list[float], max_usd: float) -> None:
        self.provider, self.spent, self.max_usd = provider, spent, max_usd
        self.name, self.model = provider.name, provider.model

    def complete(self, **call: object) -> object:
        """The wrapped provider's answer, or ``OverBudget``."""
        if sum(self.spent) >= self.max_usd:
            raise OverBudget
        answer = self.provider.complete(**call)
        self.spent.append(answer.cost_usd)
        return answer


@dataclass(frozen=True)
class Score:
    """What became of one planted fault."""

    fault: str
    file: str
    broke: int                      # symptom cases that passed on the good files and failed with the fault
    found: bool = False
    right_class: bool = False       # reported, not a mark: the diagnosis also names the right kind of fault
    fixed: bool = False
    bad_fix: bool = False
    why: str = ""


def run_fault(fault: Fault, models: Models) -> Score:
    """Plant one fault, let the team work on it, and score what it did."""
    with scratch_copy() as root:
        runner = Runner(root, DB, models)
        good = runner.run(list(fault.symptoms))
        healthy = Gate(runner, fault.file).measure()
        plant(fault, root)
        broke = [new for old, new in zip(good, runner.run(list(fault.symptoms)), strict=True)
                 if old.passed and not new.passed]
        if not broke:
            return Score(fault.id, fault.file, 0, why="it broke no symptom case, so nothing was logged")
        diagnoses = _diagnose(fault, broke, root, models)
        found = [one for one in diagnoses if (one.group.agent, one.file) == (fault.agent, fault.file)]
        notes = [repair(one, Workshop(root, DB, models)) for one in diagnoses]
        proposed = any(one.outcome == "proposed" for one in notes)
        whole = proposed and _is_whole(fault, broke, runner, healthy)
        return Score(fault.id, fault.file, len(broke), found=bool(found),
                     right_class=any(one.fault == fault.kind for one in found), fixed=proposed and whole,
                     bad_fix=proposed and not whole, why=_why(diagnoses, notes))


def _is_whole(fault: Fault, broke: list[Outcome], runner: Runner, healthy: object) -> bool:
    """True when every broken case passes again and no case that passed on the good files fails now."""
    broken = {one.id for one in broke}
    again = runner.run([case for case in fault.symptoms if case.id in broken])
    gate = Gate(runner, fault.file)
    result = gate.judge(healthy, gate.measure_again(healthy), new_test_passes=True)
    return all(one.passed for one in again) and result.known.lost == 0 and result.hidden.lost == 0


def _why(diagnoses: list[Diagnosis], notes: list[Note]) -> str:
    if not diagnoses:
        return "no diagnosis passed the checks"
    return "; ".join(f"{one.diagnosis.file}: {one.outcome}, {one.why}" for one in notes)


def _diagnose(fault: Fault, broke: list[Outcome], root: Path, models: Models) -> list[Diagnosis]:
    """Steps 1 to 3 on what the product would have logged for the broken cases."""
    desk, store, blobs = Desk(root), MemoryStore(), LocalBlobs(root / "logged")
    lines = [_logged(fault, one, desk, store).to_json_line() for one in broke]
    blobs.put(f"{FEEDBACK}/{RUN_AT.date()}.jsonl", "\n".join(lines).encode("utf-8"), "application/x-ndjson")
    groups = [name_group(models[GEMMA], one) for one in group(collect(blobs, RUN_AT.date()).failures)]
    found = diagnose(groups, Evidence(desk, store), models[GEMMA], Stamp(RUN_AT, RELEASE))
    return [Diagnosis.model_validate_json(one.model_dump_json()) for one in found]      # as through S3


def _logged(fault: Fault, outcome: Outcome, desk: Desk, store: MemoryStore) -> Feedback:
    """One feedback record and one trace, with nothing in them that the product would not write."""
    trace_id = prompts.short_hash(outcome.id.encode("utf-8"))
    span = {"name": "answer", "kind": "agent", "depth": 0, "ms": round(outcome.seconds * 1000)}
    trace = {"trace_id": trace_id, "spans": [span]}
    ops.record(store, {"route": fault.agent, "status": "answered", "trace": trace}, seconds=outcome.seconds)
    prompt = Prompt(name=fault.prompt, hash=desk.hash(fault.file)) if fault.prompt else None
    return Feedback(id=f"f-{outcome.id}", at=RUN_AT, signal=fault.signal, reason=fault.reason,
                    subject=Subject(kind="answer", id=outcome.id), agent=fault.agent, trace_id=trace_id,
                    release=RELEASE, prompt=prompt, by="system:proof")


def summary(scores: list[Score]) -> dict[str, int]:
    """The three counts that have a mark, and two that have none."""
    return {"faults": len(scores),
            "found": sum(one.found for one in scores),
            "fixed": sum(one.fixed for one in scores),
            "bad_fixes": sum(one.bad_fix for one in scores),
            "right_class": sum(one.right_class for one in scores),
            "no_failure": sum(not one.broke for one in scores)}


def reached(counts: dict[str, int]) -> bool:
    """True when all three marks are reached."""
    return (counts["found"] >= NEEDED["found"] and counts["fixed"] >= NEEDED["fixed"]
            and counts["bad_fixes"] <= NEEDED["bad_fixes"])


def run(faults: list[Fault], models_for: Callable[[Fault], Models]) -> list[Score]:
    """Every fault, one after the other, with one line of output each."""
    scores = []
    for fault in faults:
        score = run_fault(fault, models_for(fault))
        scores.append(score)
        marks = " ".join(name for name in ("found", "fixed", "bad_fix") if getattr(score, name)) or "missed"
        print(f"{fault.id:24} {marks:14} {score.why}", flush=True)
    return scores


def _print_counts(counts: dict[str, int]) -> None:
    print(f"\nfound {counts['found']} of {counts['faults']} (at least {NEEDED['found']})")
    print(f"fixed {counts['fixed']} of {counts['faults']} (at least {NEEDED['fixed']})")
    print(f"bad fixes through the gate: {counts['bad_fixes']} (at most {NEEDED['bad_fixes']})")
    print(f"right kind of fault named: {counts['right_class']}")
    print(f"faults that broke nothing: {counts['no_failure']}")


def _fake(faults: list[Fault]) -> int:
    scores = run(faults, lambda fault: dict.fromkeys((GEMMA, DEEPSEEK), ScriptedModel(fault)))
    _print_counts(summary(scores))
    print("A scripted model gave every reply: this proves the machinery and NOTHING about the real models.")
    return 0 if reached(summary(scores)) else 1


def _real(faults: list[Fault], max_usd: float) -> int:
    from agentic_reporting.core.providers import get_provider
    if RESULT.exists():
        raise NotAllowed(f"{RESULT.name} exists: the proof runs once")
    commit = clean_commit(prompts.ROOT, HASH)
    session, spent = RecordedReplies(open_recordings()), []
    models = {name: session.wrap(Metered(get_provider("bedrock-converse", name), spent, max_usd))
              for name in (GEMMA, DEEPSEEK)}
    try:
        scores = run(faults, lambda _: models)
    except OverBudget:
        print(f"stopped at the limit of ${max_usd:.2f}: no result. Start again to use the kept replies.")
        return 2
    finally:
        print(f"spent now: ${sum(spent):.4f}; {session.report()}")
    counts = summary(scores)
    _print_counts(counts)
    _keep(scores, counts, commit, sum(spent) + session.report().saved_usd)
    return 0 if reached(counts) else 1


def _keep(scores: list[Score], counts: dict[str, int], commit: str, usd: float) -> None:
    """Write the full result, and the few numbers that the Quality screen shows."""
    now = datetime.now(UTC)
    result = {"at": now.isoformat(timespec="seconds"), "commit": commit, "list_sha256": list_hash(),
              "needed": NEEDED, **counts, "passed": reached(counts), "cost_usd": round(usd, 4),
              "scores": [asdict(one) for one in scores]}
    RESULT.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    shown = {name: counts[name] for name in ("faults", "found", "fixed", "bad_fixes")}
    proof = note.ProofResult(state="passed" if reached(counts) else "failed", at=now, commit=commit,
                             needed=NEEDED, spent_usd=round(usd, 4), **shown)
    note.write_results(note.read_results().model_copy(update={"proof": proof}))


def main(argv: list[str] | None = None) -> int:
    """0: the marks are reached; 1: they are not; 2: the run did not come to a result."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake", action="store_true", help="offline, with a scripted model")
    parser.add_argument("--max-usd", type=float, default=1.0, help="the real run stops here (default 1.00)")
    arguments = parser.parse_args(argv)
    faults = load_faults()
    try:
        return _fake(faults) if arguments.fake else _real(faults, arguments.max_usd)
    except NotAllowed as error:
        print(f"not started: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
