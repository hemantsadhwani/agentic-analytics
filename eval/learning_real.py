"""A run of the invented crowd on the real models, so that no money and no sealed list is lost (ADR-0046).

The order is the point. Everything that can go wrong for a dull reason is tried BEFORE a sealed list
counts as used: the result file is written once, the sign-in is checked, each model answers one tiny call,
and the owner's page is served. Then the list is marked, and from there each month's result is saved at once.

======================= ===================================================================================
passed, failed          a full result: every condition was measured. The list is used up
no result               the run was cut off. ``may_go_on`` is true when a service was away or somebody pressed
                        Ctrl+C: then ``--continue`` plays it again from its kept replies and goes on
not started             nothing was asked and the list is not used up
======================= ===================================================================================

Three files lie beside ``--out``: every paid reply (``.replies.jsonl``, not in Git), the owner's answers
(``.owner.json``), and the result itself. With the owner as the person, nothing on the screen or in the result
file says which words are true before the run has ended.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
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
from eval.learning_owner import Owner
from eval.learning_people import READER_MODEL, Reader
from eval.learning_tape import Tape, TapedEmbedder, TapedModel, refuse_a_random_order, write_whole

EXIT = {"passed": 0, "failed": 2, "no result": 3}       # 1: nothing was started
REHEARSAL = "rehearsal"
SAME = ("crowd", "crowd_sha256", "person", "max_usd")   # a run goes on only with these unchanged
Bill = Callable[[], tuple[float, int]]


@dataclass
class RealModels:
    models: Models
    bill: Bill                              # (dollars, calls to the models that write)
    try_out: Callable[[], None]             # one tiny call to each model; raises when one does not answer
    open_documents: Callable[[], None]      # the product's own documents, embedded in memory


class Journal:
    """The result file, written again after every month. Without a path nothing is written."""

    def __init__(self, args: argparse.Namespace, about: dict[str, Any]) -> None:
        self.out = args.out
        self.body = {**about, "models": "real", "person": args.person, "max_usd": args.max_usd}
        if args.answered_by:
            self.body["answered_by"] = args.answered_by
        before = json.loads(self.out.read_text("utf-8")) if self.out and self.out.exists() else None
        if args.go_on:
            self._refuse_another_run(before)
        elif args.crowd in proof.SEALED and before and before.get("outcome") != "not started":
            raise SystemExit("this --out file holds a result already: choose another name")

    def _refuse_another_run(self, before: dict[str, Any] | None) -> None:
        if before is None or before.get("outcome") in ("passed", "failed"):
            raise SystemExit("--continue needs the --out file of an interrupted run")
        other = [name for name in SAME if before.get(name) != self.body.get(name)]
        if other or not proof._same_code(before["commit"]):
            raise SystemExit(f"the interrupted run was another one: {', '.join(other) or 'the code'} differs")

    def write(self, outcome: str, **more: Any) -> None:
        self.body |= {"outcome": outcome, **more}
        if self.out is not None:
            write_whole(self.out, json.dumps(self.body, indent=1, ensure_ascii=False) + "\n")

    def open(self) -> None:
        """The first version, before anything is asked: a wrong folder shows now, not after the run."""
        try:
            self.write("not started")
        except OSError as error:
            raise SystemExit(f"--out cannot be written, so nothing was started: {error}") from error


def beside(out: Path, ending: str) -> Path:
    """"learning_proof3.json" → "learning_proof3.owner.json"."""
    return out.with_suffix(ending)


def real_models(args: argparse.Namespace, tape: Tape) -> RealModels:
    """Gemma answers, DeepSeek drafts, Titan finds documents. Without the owner, gpt-oss reads the papers in
    place of a person. One cap over the models that write."""
    from agentic_reporting.providers.router import get_provider
    embedder, writers = PatientEmbedder(TapedEmbedder(get_embedder("titan"), tape)), []

    def counted(role: str, *names: str, remember: bool = False) -> Counted:
        def left() -> float:
            return args.max_usd - sum(writer.spent for writer in writers if writer is not own)
        own = Counted(TapedModel(get_provider("bedrock-converse", *names), tape, role), left, remember)
        writers.append(own)
        return own
    chat_model = counted("chat", remember=True)
    asker, drafter = counted("asker"), counted("drafter", "deepseek.v3.2")
    person = _owner(args) if args.person == "owner" else Reader(counted("reader", READER_MODEL))
    index, (chunks, _) = memory_index(embedder), load_chunks(DB)

    def bill() -> tuple[float, int]:
        usd = sum(writer.spent for writer in writers) + embedder.cost_usd
        return round(usd, 6), sum(writer.calls for writer in writers)

    def try_out() -> None:
        embedder.embed(["ok"], kind="query")
        for writer in writers[1:]:                      # the asker is the chat's model
            writer.complete(system="Answer with the word ok.", max_tokens=200,
                            messages=[{"role": "user", "content": "ok?"}])
    models = Models(chat_model, drafter, chat.Documents(chunks, chat_model, index), asker, person)
    return RealModels(models, bill, try_out, lambda: index.sync(chunks))     # in memory: no store is read


def _owner(args: argparse.Namespace) -> Owner:
    return Owner(beside(args.out, ".owner.json"), go_on=args.go_on, port=args.port)


def rehearse(args: argparse.Namespace, crowd: dict[str, Any]) -> int:
    """The third proof's whole path with stand-in models, the owner's page included. $0 and no proof."""
    vars(args).update(crowd=REHEARSAL, max_usd=1.0)
    about = {"crowd": REHEARSAL, "crowd_sha256": None, "a_proof": False, **proof.commit()}
    return run_real(args, crowd, about)


def _stand_ins(args: argparse.Namespace, crowd: dict[str, Any], tape: Tape) -> RealModels:
    offline = learning_eval.offline_models(crowd, honest=args.model == "honest")
    chat_model = Counted(TapedModel(offline.chat, tape, "chat"), lambda: 1.0)
    asker = Counted(TapedModel(offline.chat, tape, "asker"), lambda: 1.0, remember=False)
    drafter = Counted(TapedModel(offline.drafter, tape, "drafter"), lambda: 1.0, remember=False)

    def bill() -> tuple[float, int]:
        return 0.0, chat_model.calls + asker.calls + drafter.calls
    models = replace(offline, chat=chat_model, asker=asker, drafter=drafter, person=_owner(args))
    return RealModels(models, bill, lambda: None, lambda: None)


def run_real(args: argparse.Namespace, crowd: dict[str, Any], about: dict[str, Any]) -> int:
    sealed, owner = args.crowd in proof.SEALED, args.person == "owner"
    if args.out is None and (sealed or owner or args.go_on):
        raise SystemExit("this run needs --out: its results are shown nowhere else")
    if owner or args.go_on:
        refuse_a_random_order()
    with proof.only_one_run(args.crowd):
        if sealed:
            proof.refuse_a_second_run(args.crowd, args.go_on)
            proof.refuse_changed_code()
        journal = Journal(args, about)
        journal.open()
        real = _ready_models(args, crowd)
        person = real.models.person
        with person if owner else nullcontext():
            if sealed:
                proof.note_start(args.crowd, about["crowd_sha256"], args.go_on)
            outcome = _measured(crowd, real, journal, args.crowd)
            if sealed:
                proof.note_end(args.crowd, outcome, journal.body.get("may_be_repeated", False),
                               journal.body.get("may_go_on", False))
            if owner:
                person.end("stopped" if outcome == "no result" else "finished")
    return EXIT[outcome]


def _ready_models(args: argparse.Namespace, crowd: dict[str, Any]) -> RealModels:
    """The models, after each has answered once. A failure here uses up nothing."""
    try:
        tape = Tape(beside(args.out, ".replies.jsonl") if args.out else None, args.go_on)
        if args.crowd == REHEARSAL:
            return _stand_ins(args, crowd, tape)
        proof.check_sign_in()
        real = real_models(args, tape)
        real.try_out()
    except (Exception, ServiceAway) as error:
        raise SystemExit(f"not started, and nothing is used up: {type(error).__name__}: {error}") from error
    return real


def _judged(name: str, played: dict[str, Any]) -> dict[str, Any]:
    """Each proof is judged by the conditions that were fixed before it."""
    if name in (*proof3.WITH_AN_APPROVER, REHEARSAL):
        return proof3.judge(played)
    return learning_eval.judge(played, name in proof.SEALED)


def _measured(crowd: dict[str, Any], real: RealModels, journal: Journal, name: str) -> str:
    """Play, judge and save. Returns the outcome; whatever stops the play is "no result", never "failed"."""
    calls_before, outcome = real.bill()[1], ""
    owner = real.models.person if isinstance(real.models.person, Owner) else None

    def about_the_run() -> dict[str, Any]:
        bill = {"cost_usd": real.bill()[0], "model_calls": real.bill()[1]}
        return bill | ({"the_owner_took": owner.times()} if owner else {})

    def save(so_far: dict[str, Any]) -> None:
        told = {part: value for part, value in so_far.items() if part != "words" or not owner}
        journal.write("running", **about_the_run(), **told)       # "words" says which of them are true
    try:
        journal.write("running", **about_the_run())
        real.open_documents()
        months = proof3.MONTHS if name in (*proof3.WITH_AN_APPROVER, REHEARSAL) else learning_eval.MONTHS
        played = learning_eval.played(crowd, real.models, save=save, months=months)
        if real.bill()[1] == calls_before:
            raise RuntimeError("no model was asked a single question")
        checks = _judged(name, played)
        outcome = "passed" if checks["passed"] else "failed"
        journal.write(outcome, **about_the_run(), checks=checks, **played)
    except BaseException as error:  # noqa: BLE001  every way to stop leaves its reason and what was measured
        if outcome:                             # all was measured, only the file failed: write it again
            journal.write(outcome)
            return _shown(outcome, journal, name)
        away = isinstance(error, ServiceAway)
        journal.write("no result", **about_the_run(), stopped=repr(error)[:300],
                      may_be_repeated=away and not owner,
                      may_go_on=away or isinstance(error, KeyboardInterrupt))
        print(f"NO RESULT ({type(error).__name__}): this says nothing about the loop. What was measured "
              f"until then is in {journal.out}")
        if journal.body["may_go_on"] and journal.out:
            print("The same command with --continue goes on from here.")
        return "no result"
    return _shown(outcome, journal, name)


def _shown(outcome: str, journal: Journal, name: str) -> str:
    """With the owner as the person, no number: they may be looking at this screen."""
    cost, calls = journal.body["cost_usd"], journal.body["model_calls"]
    if journal.body["person"] == "owner":
        print(f"The run is finished. Cost ${cost:.4f}, {calls} model calls. The result is in {journal.out}")
        return outcome
    learning_eval.show(journal.body, name in proof.SEALED)
    print(f"{outcome.upper()}. cost ${cost:.4f}, {calls} model calls")
    return outcome
