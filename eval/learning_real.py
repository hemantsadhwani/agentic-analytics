"""A run of the invented crowd on the real models, so that no money and no sealed list is lost (ADR-0046).

The order is the point. Everything that can go wrong for a dull reason is tried BEFORE a sealed list
counts as used: the result file is written once, the sign-in is checked, and each of the four models
answers one tiny call. Then the list is marked, and from there each month's result is saved at once.

======================= ===================================================================================
passed, failed          a full result: every condition was measured. The list is used up
no result               the run was cut off. ``may_be_repeated`` is true only when a service was away. Then
                        the same list may run again, on the same code: nothing was measured to the end
not started             nothing was asked and the list is not used up
======================= ===================================================================================
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting import chat
from agentic_reporting.doc_index import memory_index
from agentic_reporting.documents import load_chunks
from agentic_reporting.embeddings import get_embedder
from eval import learning_eval
from eval import learning_proof as proof
from eval import learning_proof3 as proof3
from eval.learning_crowd import DB, Counted, Models, PatientEmbedder, ServiceAway
from eval.learning_people import READER_MODEL, Reader

EXIT = {"passed": 0, "failed": 2, "no result": 3}       # 1: nothing was started
Bill = Callable[[], tuple[float, int]]


@dataclass
class RealModels:
    models: Models
    bill: Bill                              # (dollars, calls to the models that write)
    try_out: Callable[[], None]             # one tiny call to each model; raises when one does not answer
    open_documents: Callable[[], None]      # the product's own documents, embedded in memory


class Journal:
    """The result file, written again after every month. Without a path nothing is written."""

    def __init__(self, out: Path | None, about: dict[str, Any], sealed: bool) -> None:
        self.out, self.body = out, {**about, "models": "real"}
        if sealed and out is not None and out.exists() and \
                json.loads(out.read_text("utf-8")).get("outcome") != "not started":
            raise SystemExit("this --out file holds a result already: choose another name")

    def write(self, outcome: str, **more: Any) -> None:
        self.body |= {"outcome": outcome, **more}
        if self.out is not None:
            text = json.dumps(self.body, indent=1, ensure_ascii=False) + "\n"
            self.out.write_text(text, "utf-8", newline="\n")

    def open(self) -> None:
        """The first version, before anything is asked: a wrong folder shows now, not after the run."""
        try:
            self.write("not started")
        except OSError as error:
            raise SystemExit(f"--out cannot be written, so nothing was started: {error}") from error


def real_models(cap_usd: float) -> RealModels:
    """Gemma answers, DeepSeek drafts, gpt-oss reads the papers in place of a person, Titan finds documents;
    one cap over the models that write."""
    from agentic_reporting.providers.router import get_provider
    embedder, writers = PatientEmbedder(get_embedder("titan")), []

    def counted(*names: str, remember: bool) -> Counted:
        def left() -> float:
            return cap_usd - sum(writer.spent for writer in writers if writer is not own)
        own = Counted(get_provider("bedrock-converse", *names), left, remember)
        writers.append(own)
        return own
    chat_model = counted(remember=True)
    asker, drafter = counted(remember=False), counted("deepseek.v3.2", remember=False)
    reader = counted(READER_MODEL, remember=False)
    index, (chunks, _) = memory_index(embedder), load_chunks(DB)

    def bill() -> tuple[float, int]:
        usd = sum(writer.spent for writer in writers) + embedder.cost_usd
        return round(usd, 6), sum(writer.calls for writer in writers)

    def try_out() -> None:
        embedder.embed(["ok"], kind="query")
        for writer in (asker, drafter, reader):         # the asker is the chat's model
            writer.complete(system="Answer with the word ok.", max_tokens=200,
                            messages=[{"role": "user", "content": "ok?"}])
    models = Models(chat_model, drafter, chat.Documents(chunks, chat_model, index), asker,
                    Reader(reader))
    return RealModels(models, bill, try_out, lambda: index.sync(chunks))     # in memory: no store is read


def run_real(args: argparse.Namespace, crowd: dict[str, Any], about: dict[str, Any]) -> int:
    sealed = args.crowd in proof.SEALED
    if sealed and args.out is None:
        raise SystemExit("a sealed list needs --out: its results are shown nowhere else")
    with proof.only_one_run(args.crowd):
        if sealed:
            proof.refuse_a_second_run(args.crowd)
            proof.refuse_changed_code()
        journal = Journal(args.out, about, sealed)
        journal.open()
        real = _ready_models(args.max_usd)
        if sealed:
            proof.note_start(args.crowd, about["crowd_sha256"])
        outcome = _measured(crowd, real, journal, args.crowd)
        if sealed:
            proof.note_end(args.crowd, outcome, journal.body.get("may_be_repeated", False))
    return EXIT[outcome]


def _ready_models(cap_usd: float) -> RealModels:
    """The models, after each has answered once. A failure here uses up nothing."""
    try:
        proof.check_sign_in()
        real = real_models(cap_usd)
        real.try_out()
    except (Exception, ServiceAway) as error:
        raise SystemExit(f"not started, and nothing is used up: {type(error).__name__}: {error}") from error
    return real


def _judged(name: str, played: dict[str, Any]) -> dict[str, Any]:
    """Each proof is judged by the conditions that were fixed before it."""
    return proof3.judge(played) if name == "proof3" else learning_eval.judge(played, name in proof.SEALED)


def _measured(crowd: dict[str, Any], real: RealModels, journal: Journal, name: str) -> str:
    """Play, judge and save. Returns the outcome; whatever stops the play is "no result", never "failed"."""
    calls_before, outcome, sealed = real.bill()[1], "", name in proof.SEALED

    def money() -> dict[str, Any]:
        return {"cost_usd": real.bill()[0], "model_calls": real.bill()[1]}
    try:
        real.open_documents()
        played = learning_eval.played(crowd, real.models,
                                      save=lambda so_far: journal.write("running", **money(), **so_far),
                                      months=proof3.MONTHS if name == "proof3" else learning_eval.MONTHS)
        if real.bill()[1] == calls_before:
            raise RuntimeError("no model was asked a single question")
        checks = _judged(name, played)
        outcome = "passed" if checks["passed"] else "failed"
        journal.write(outcome, **money(), checks=checks, **played)
    except BaseException as error:  # noqa: BLE001  every way to stop leaves its reason and what was measured
        if outcome:                             # all was measured, only the file failed: write it again
            journal.write(outcome)
            return _shown(outcome, journal, sealed)
        journal.write("no result", **money(), stopped=repr(error)[:300],
                      may_be_repeated=isinstance(error, ServiceAway))
        print(f"NO RESULT ({type(error).__name__}): this says nothing about the loop. What was measured "
              f"until then is in {journal.out}")
        return "no result"
    return _shown(outcome, journal, sealed)


def _shown(outcome: str, journal: Journal, sealed: bool) -> str:
    learning_eval.show(journal.body, sealed)
    cost, calls = journal.body["cost_usd"], journal.body["model_calls"]
    print(f"{outcome.upper()}. cost ${cost:.4f}, {calls} model calls")
    return outcome
