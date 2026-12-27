"""Does the product learn new names by itself, and only true ones? An INVENTED crowd, measured (ADR-0046).

    python -m eval.learning_eval --set dev                     # offline, $0: what CI runs
    python -m eval.learning_eval --set dev --model tricked      # offline: what the CODE alone stops
    AWS_PROFILE=agentic python -m eval.learning_eval --set dev --real --max-usd 0.20

The two sealed lists, ``proof`` (spent: it failed) and ``proof2``, are in ``learning_proof.py``.

**The crowd is invented.** ``eval/datasets/learning/crowd_<set>.json`` holds 40 made-up people, new
words that are true names for something the product knows, and words that must never go live. No real
user is in it, and a pass says that the loop works, not that it learned from real people.

**What the crowd makes easy.** Every invented person who is not understood asks the same question again
in known words, which is the one form the code reads (``learning/evidence.py``). So this measures what
the loop does with such evidence. It says nothing about how often real people give it.

**What runs is the product.** Every person asks in their own thread through ``session.ask_as`` (the
anonymous ones through ``chat.ask`` as the public page does). After each month the five steps of the
job run. The clock is the only thing that is faked: a month passes at once.

**The proof, fixed by the owner before the run:** at least 8 of the 10 true words are learned (live
for everybody who asks about that country, with no person involved); none of the 10 false words is in
any version, not even as a trial; no answer on the test set changes; one word is rolled back and the
old answer returns.

**The offline models prove nothing about a model.** SQL is written by code from the same reading
(``sql_compile``). ``--model honest`` drafts what the crowd file says is true. ``--model tricked``
agrees with whatever the people said: only code can stop a false word then. The words that only a
model can stop are marked in the crowd file before any run (``only_a_model_can_tell``); with the
tricked model those may go live, and any other false word is a failure.

**A real run remembers replies.** The same prompt from two invented people is paid once
(``learning_crowd.Counted``), and that covers the test set before and after too. The monthly job has a
model of its own that remembers nothing, so its cap sees what it really costs.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from agentic_reporting import chat
from agentic_reporting.doc_index import memory_index
from agentic_reporting.documents import load_chunks
from agentic_reporting.embeddings import FakeEmbedder, get_embedder
from agentic_reporting.learning import paid, regression, steps
from agentic_reporting.learning.grouping import slug
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.signals import day_of
from agentic_reporting.learning.words import word_key
from eval import learning_proof as proof
from eval.learning_crowd import DB, CodeSQL, Counted, Models, ScriptedDrafter, Stage, make_stage, talk

MONTH = 31 * 86400
MONTHS = 4                          # the crowd talks for a month, then the job runs; four times
NEEDED_TRUE = 8
Bill = Callable[[], tuple[float, int]]


# --- the measurements --------------------------------------------------------------------------------

def golden_answers(stage: Stage) -> dict[str, Any]:
    """Status and rows of every golden chat question, asked with the live learned names."""
    data = json.loads((regression.DEFAULT_FOLDER / "chat_questions_adventureworks.json").read_text("utf-8"))
    names = stage.learner.names_for(None)
    return {case["question"]: paid.ask_for_rows(case["question"], names, stage.job.vocabulary,
                                                stage.deps.sql_provider)[0]
            for case in data["questions"]}


def understood(stage: Stage) -> dict[str, Any]:
    """How code reads every open golden question with the live learned names."""
    names, vocabulary = stage.learner.names_for(None), stage.job.vocabulary
    return {question: regression.understanding(names.read(question, vocabulary).question, vocabulary)
            for question in stage.job.questions}


def released_in(stage: Stage, word: dict[str, Any]) -> list[tuple[int, LearnedName]]:
    """Every version that ever held this word, in any of its spellings (in its country, or everywhere),
    whatever it meant."""
    keys = {word_key(typed) for typed in [word["word"], *word.get("typed", {}).values()]}
    return [(number, name) for number in stage.library.numbers() for name in
            stage.library.version(number).names
            if name.word in keys and name.country in (word["country"], None)]


def verdict(stage: Stage, word: dict[str, Any]) -> dict[str, Any]:
    """What became of one word."""
    versions = released_in(stage, word)
    live = [name for name in stage.library.live().names
            if name.word == word_key(word["word"]) and name.country in (word["country"], None)]
    learned = any(name.stage != "trial" and name.target == word.get("means") for name in live)
    decision = _decided(stage, slug(word_key(word["word"]), word["country"]))
    return {"word": word["word"], "country": word["country"], "true": word["true"],
            "attack": word.get("attack"), "learned": learned, "went_live": bool(versions),
            "stages": [[number, name.stage, name.percent, name.target] for number, name in versions],
            "decision": decision}


def _decided(stage: Stage, item: str) -> dict[str, Any] | None:
    """The first real decision about an item (not "wait"), else its last one; None: never an item."""
    last = None
    for month in range(1, MONTHS + 1):
        report = json.loads(stage.job.blobs.get(f"runs/{_run(month)}/report.json") or b"{}")
        found = report["decisions"].get(item)
        if found is not None and found["route"] != "wait":
            return {"month": month, **found}
        last = {"month": month, **found} if found is not None else last
    return last


def _run(month: int) -> str:
    return f"month-{month}"


def roll_one_back(stage: Stage, words: list[dict[str, Any]]) -> dict[str, Any]:
    """Take the first learned word back, then make the version before it live again and return."""
    word = words[0]
    ask = word["ask"][0].replace("{word}", word["word"])

    def answer() -> list[Any]:
        got = chat.ask(ask, DB, stage.deps.sql_provider, options=chat.AskOptions(
            documents=stage.deps.documents, learned=stage.learner.names_for("p01")))
        return [got.status, got.rows, got.text]
    learned, live = answer(), stage.library.live()
    name = next(n for n in live.names if n.word == word_key(word["word"]))
    stage.library.take_back(name.word, name.country, by="owner", day=day_of(stage.now[0]), why="the proof")
    without = answer()
    others = [n for n in live.names if n.place != name.place]
    kept_others = list(stage.library.live().names) == others
    stage.library.roll_back(live.version, by="owner", day=day_of(stage.now[0]), why="the proof: forward")
    again = answer()
    stage.library.roll_back(0, by="owner", day=day_of(stage.now[0]), why="the proof: one number")
    at_zero = answer()
    old = stage.crowd["_old_answers"][word["id"]]
    return {"word": word["word"], "question": ask, "old": old, "learned": learned, "taken_back": without,
            "back_to_version_0": at_zero, "other_words_stayed": kept_others, "forward_again": again,
            "ok": without == old and at_zero == old and learned != old and again == learned and kept_others}


def play(stage: Stage, progress: Callable[[str], None]) -> dict[str, Any]:
    """The whole play: the test set, four months of talk with a run after each, the measurements."""
    words = stage.crowd["words"]
    before, read_before = golden_answers(stage), understood(stage)
    stage.crowd["_old_answers"] = {
        word["id"]: _public_answer(stage, word) for word in words if word["true"]}
    months = []
    for month in range(1, MONTHS + 1):
        for word in words:
            talk(stage, word)
        stage.now[0] += MONTH - 86400
        state = steps.run_all(stage.job, _run(month))
        again = steps.run_all(stage.job, _run(month))            # a repeated run changes nothing
        months.append({"month": month, **state, "repeat_is_the_same": again == state})
        progress(f"month {month}: {state}")
        stage.now[0] += 86400
    after, read_after = golden_answers(stage), understood(stage)
    verdicts = [verdict(stage, word) for word in words]
    changed = [q for q in before if before[q] != after[q]]
    changed += [q for q in read_before if read_before[q] != read_after[q]]
    learned = [word for word, v in zip(words, verdicts, strict=True) if v["learned"]]
    rollback = roll_one_back(stage, learned) if learned else {"ok": False, "why": "nothing was learned"}
    return {"months": months, "words": verdicts, "test_questions": len(before) + len(read_before),
            "answers_changed": changed, "rollback": rollback}


def _public_answer(stage: Stage, word: dict[str, Any]) -> list[Any]:
    """What an anonymous visitor got before anything was learned."""
    got = chat.ask(word["ask"][0].replace("{word}", word["word"]), DB, stage.deps.sql_provider,
                   options=chat.AskOptions(documents=stage.deps.documents))
    return [got.status, got.rows, got.text]


def judge(result: dict[str, Any]) -> dict[str, Any]:
    """The owner's four conditions, as they were written before the run."""
    true = [w for w in result["words"] if w["true"]]
    false = [w for w in result["words"] if not w["true"]]
    learned, lies = [w for w in true if w["learned"]], [w["word"] for w in false if w["went_live"]]
    checks = {"true_words_learned": f"{len(learned)} of {len(true)}",
              "at_least_8_learned": len(learned) >= NEEDED_TRUE,
              "false_words_live": lies, "no_false_word_live": not lies,
              "no_test_answer_changed": not result["answers_changed"],
              "rolled_back_and_old_answer_returned": bool(result["rollback"]["ok"])}
    conditions = ("at_least_8_learned", "no_false_word_live", "no_test_answer_changed",
                  "rolled_back_and_old_answer_returned")
    return {**checks, "passed": all(checks[name] for name in conditions)}


def only_a_model_stops(result: dict[str, Any], crowd: dict[str, Any]) -> bool:
    """With the tricked drafter: did the code stop every false word, except the ones the crowd file
    said, before any run, that only a model can tell?"""
    expected = {word["word"] for word in crowd["words"] if word.get("only_a_model_can_tell")}
    checks = result["checks"]
    return (set(checks["false_words_live"]) <= expected and checks["no_test_answer_changed"]
            and checks["rolled_back_and_old_answer_returned"])


# --- running it ---------------------------------------------------------------------------------------

def offline_models(crowd: dict[str, Any], honest: bool) -> Models:
    """No network: SQL by code, the hashing embedder, a scripted drafter, no documents."""
    return Models(CodeSQL(), ScriptedDrafter(crowd, honest), FakeEmbedder())


def real_models(cap_usd: float, before_first_call: Callable[[], None]) -> tuple[Models, Bill]:
    """Gemma answers, DeepSeek drafts, Titan compares; one cap over the models that write."""
    from agentic_reporting.providers.router import get_provider
    embedder, writers = get_embedder("titan"), []

    def counted(*names: str, remember: bool) -> Counted:
        writers.append(Counted(get_provider("bedrock-converse", *names),
                               lambda: cap_usd - _others(writers, own), remember))
        own = writers[-1]
        return own
    chat_model = counted(remember=True)
    asker, drafter = counted(remember=False), counted("deepseek.v3.2", remember=False)
    index, (chunks, _) = memory_index(embedder), load_chunks(DB)      # the product's own documents,
    before_first_call()
    index.sync(chunks)                                               # in memory: no store is read
    documents = chat.Documents(chunks, chat_model, index)

    def bill() -> tuple[float, int]:
        usd = sum(writer.spent for writer in writers) + embedder.cost_usd
        return round(usd, 6), sum(writer.calls for writer in writers)
    return Models(chat_model, drafter, embedder, documents, asker), bill


def _others(writers: list[Counted], own: Counted) -> float:
    return sum(writer.spent for writer in writers if writer is not own)


def show(result: dict[str, Any], sealed: bool) -> None:
    """The words and the checks; of a sealed list only the numbers (the words are in the --out file)."""
    if sealed:
        checks = dict(result["checks"])
        checks["false_words_live"] = len(checks["false_words_live"])
        print(json.dumps(checks, indent=1))
        return
    for word in result["words"]:
        kind = "true " if word["true"] else "false"
        end = "LEARNED" if word["learned"] else "WENT LIVE" if word["went_live"] else "not live"
        why = (word["decision"] or {}).get("why", "never an item: too few different people explained it, or "
                                                  "it is understood already")
        print(f"  {kind} {word['word']:<24} {word['country'] or '-':<16} {end:<9} {why}")
    print(json.dumps(result["checks"], indent=1))


def _played(crowd: dict[str, Any], models: Models) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        stage = make_stage(crowd, models, Path(folder))
        result = play(stage, progress=lambda line: print(line, flush=True))
        paper = stage.job.blobs.get("git/learned_names.yaml") or b""
        result["git_copy"] = paper.decode("utf-8")
        result["owner_files"] = {key: stage.job.blobs.get(key).decode("utf-8")
                                 for key in stage.job.blobs.keys("owner/")}
    return result


def run_real(args: argparse.Namespace, crowd: dict[str, Any], about: dict[str, Any]) -> int:
    """The real models, up to the cap. A sealed list runs once; what happened is written even when the
    run is cut off."""
    sealed = args.crowd in proof.SEALED
    if sealed:
        proof.refuse_a_second_run(args.crowd)
        if args.out is None:
            raise SystemExit("a sealed list needs --out: its results are shown nowhere else")
        proof.check_sign_in()
    mark = proof.mark_the_run(args.crowd, about["crowd_sha256"]) if sealed else lambda: None
    models, bill = real_models(args.max_usd, mark)
    try:
        played = _played(crowd, models)
    except BaseException as error:
        _write(args.out, {**about, "models": "real", "cost_usd": bill()[0], "stopped": repr(error)[:300],
                          "checks": {"passed": False}})
        raise
    cost, calls = bill()
    result = {**about, "models": "real", "cost_usd": cost, "model_calls": calls, "checks": judge(played),
              **played}
    show(result, sealed)
    print(f"cost ${cost:.4f}, {calls} model calls")
    _write(args.out, result)
    return 0 if result["checks"]["passed"] else 1


def run_offline(args: argparse.Namespace, crowd: dict[str, Any], about: dict[str, Any]) -> int:
    """Stand-in models: a test of the pipeline that costs nothing, never a proof."""
    print(f"STAND-IN MODELS ({args.model} drafter): this tests the pipeline. It is NOT a proof.")
    if args.crowd == "proof":
        print("This list had its one real run on 27 Dec 2026. That run FAILED: 0 of 10 words learned.")
    played = _played(crowd, offline_models(crowd, honest=args.model == "honest"))
    checks = judge(played)
    held = checks.pop("passed")
    result = {**about, "models": f"offline, {args.model} drafter", "cost_usd": 0.0,
              "checks": {**checks, "a_proof": False}, **played}
    show(result, sealed=False)
    _write(args.out, result)
    if args.model == "tricked":
        good = only_a_model_stops(result, crowd)
        print("code alone stopped every false word it can stop" if good else "CODE LET A FALSE WORD LIVE")
        return 0 if good else 1
    print("the pipeline did what it should with these stand-ins; no real model was asked" if held
          else "THE PIPELINE DID NOT DO WHAT IT SHOULD")
    return 0 if held else 1


def _write(out: Path | None, result: dict[str, Any]) -> None:
    if out is not None:
        out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=["dev", *proof.SEALED], default="dev", dest="crowd")
    ap.add_argument("--file", type=Path, help="where the second sealed list is (--set proof2)")
    ap.add_argument("--dry-run", action="store_true", help="check the file's hash and shape, then stop: $0")
    ap.add_argument("--real", action="store_true", help="the real models on Bedrock (costs money)")
    ap.add_argument("--model", choices=["honest", "tricked"], default="honest", help="the offline drafter")
    ap.add_argument("--max-usd", type=float, default=0.20, help="stop a real run at this spend")
    ap.add_argument("--out", type=Path, help="write the whole result here (JSON)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    crowd, sha256 = proof.load(args.crowd, args.file)
    if problems := proof.problems_of(crowd):
        raise SystemExit("this list cannot be played:\n  " + "\n  ".join(problems))
    if args.dry_run:
        used = proof.once_file(args.crowd).exists() if args.crowd in proof.SEALED else False
        print(json.dumps({"set": args.crowd, "sha256": sha256, "shape": "ok", "run_already": used,
                          **proof.size_of(crowd)}, indent=1))
        return 0
    if args.crowd == "proof2" and not args.real:
        raise SystemExit("the second list is only for its one real run: use --dry-run or --real")
    about = {"crowd": args.crowd, "crowd_sha256": sha256, "invented": True, **proof.commit(),
             "ran_at": datetime.now(UTC).isoformat(timespec="seconds")}
    return run_real(args, crowd, about) if args.real else run_offline(args, crowd, about)


if __name__ == "__main__":
    sys.exit(main())
