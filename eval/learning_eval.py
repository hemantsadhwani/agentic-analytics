"""Does the product learn new names by itself, and only true ones? An INVENTED crowd, measured (ADR-0046).

    python -m eval.learning_eval --set dev                     # offline, $0: what CI runs
    python -m eval.learning_eval --set dev --model tricked      # offline: what the CODE alone stops
    AWS_PROFILE=agentic python -m eval.learning_eval --set dev --real --max-usd 0.20
    AWS_PROFILE=agentic python -m eval.learning_eval --set proof --real --max-usd 0.40   # ONCE

**The crowd is invented.** ``eval/datasets/learning/crowd_<set>.json`` holds 40 made-up people, 10 new
words that are true names for something the product knows, and 10 words that must never go live. No
real user is in it, and a pass says that the loop works, not that it learned from real people.

**What runs is the product.** Every person asks in their own thread through ``session.ask_as`` (the
anonymous ones through ``chat.ask`` as the public page does). When a word is not understood they ask
again in words the product knows, as the file says. After each month the five steps of the job run.
The clock is the only thing that is faked: a month passes at once.

**The proof, fixed by the owner before the run:** at least 8 of the 10 true words are learned (live
for everybody who asks about that country, with no person involved); none of the 10 false words is in
any version, not even as a trial; no answer on the test set changes; one word is rolled back and the
old answer returns.

**The offline models.** SQL is written by code from the same reading (``sql_compile``). ``--model
honest`` drafts what the crowd file says is true: it proves the pipeline, not a model. ``--model
tricked`` agrees with whatever the people said: only code can stop a false word then. The words that
only a model can stop are marked in the crowd file before any run (``only_a_model_can_tell``); with
the tricked model those may go live, and any other false word is a failure.

**The proof set runs once on the real models.** The run needs the file's hash to match
``crowd_proof.sha256`` and refuses when ``eval/results/learning_proof.once`` exists.
"""

from __future__ import annotations

import argparse
import hashlib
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
from agentic_reporting.learning import regression, steps
from agentic_reporting.learning.grouping import slug
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.signals import day_of
from agentic_reporting.learning.words import word_key
from eval.learning_crowd import DB, CodeSQL, Models, Remembering, ScriptedDrafter, Stage, make_stage, talk

CROWDS = Path(__file__).resolve().parent / "datasets" / "learning"
RESULTS = Path(__file__).resolve().parent / "results"
ONCE = RESULTS / "learning_proof.once"
MONTH = 31 * 86400
MONTHS = 4                          # the crowd talks for a month, then the job runs; four times
NEEDED_TRUE = 8


# --- the measurements --------------------------------------------------------------------------------

def golden_answers(stage: Stage) -> dict[str, Any]:
    """Status and rows of every golden chat question, asked with the live learned names."""
    data = json.loads((regression.DEFAULT_FOLDER / "chat_questions_adventureworks.json").read_text("utf-8"))
    names = stage.learner.names_for(None)
    return {case["question"]: regression.ask_for_rows(case["question"], names, stage.job.vocabulary,
                                                      stage.deps.sql_provider)[0]
            for case in data["questions"]}


def understood(stage: Stage) -> dict[str, Any]:
    """How code reads every open golden question with the live learned names."""
    names, vocabulary = stage.learner.names_for(None), stage.job.vocabulary
    return {question: regression.understanding(names.read(question, vocabulary).question, vocabulary)
            for question in stage.job.questions}


def released_in(stage: Stage, word: dict[str, Any]) -> list[tuple[int, LearnedName]]:
    """Every version that ever held this word (in its country, or everywhere), whatever it meant."""
    key = word_key(word["word"])
    return [(number, name) for number in stage.library.numbers() for name in
            stage.library.version(number).names
            if name.word == key and name.country in (word["country"], None)]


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

def load_crowd(name: str) -> tuple[dict[str, Any], str]:
    raw = (CROWDS / f"crowd_{name}.json").read_bytes().replace(b"\r\n", b"\n")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def offline_models(crowd: dict[str, Any], honest: bool) -> Models:
    """No network: SQL by code, the hashing embedder, a scripted drafter, no documents."""
    return Models(CodeSQL(), ScriptedDrafter(crowd, honest), FakeEmbedder())


def real_models(cap_usd: float) -> tuple[Models, Callable[[], tuple[float, int]]]:
    """Gemma answers, DeepSeek drafts, Titan compares; one cap over the two that write."""
    from agentic_reporting.providers.router import get_provider
    embedder = get_embedder("titan")
    chat_model = Remembering(get_provider("bedrock-converse"), lambda: cap_usd - drafter.spent)
    drafter = Remembering(get_provider("bedrock-converse", "deepseek.v3.2"),
                          lambda: cap_usd - chat_model.spent)
    index, (chunks, _) = memory_index(embedder), load_chunks(DB)      # the product's own documents,
    index.sync(chunks)                                               # in memory: no store is read
    documents = chat.Documents(chunks, chat_model, index)

    def bill() -> tuple[float, int]:
        usd = chat_model.spent + drafter.spent + embedder.cost_usd
        return round(usd, 6), chat_model.calls + drafter.calls
    return Models(chat_model, drafter, embedder, documents), bill


def check_sealed(sha256: str) -> None:
    """The proof set runs once on the real models, and only the file that was committed."""
    wanted = (CROWDS / "crowd_proof.sha256").read_text("utf-8").split()[0]
    if sha256 != wanted:
        raise SystemExit("crowd_proof.json is not the committed one: its hash differs")
    if ONCE.exists():
        raise SystemExit(f"the proof has been run already: {ONCE.read_text('utf-8').strip()}")
    ONCE.write_text(f"{datetime.now(UTC).isoformat(timespec='seconds')} {sha256}\n", "utf-8")


def show(result: dict[str, Any]) -> None:
    for word in result["words"]:
        kind = "true " if word["true"] else "false"
        end = "LEARNED" if word["learned"] else "WENT LIVE" if word["went_live"] else "not live"
        why = (word["decision"] or {}).get("why", "never an item: too few different people used it, or "
                                                  "it is understood already")
        print(f"  {kind} {word['word']:<24} {word['country'] or '-':<16} {end:<9} {why}")
    print(json.dumps(result["checks"], indent=1))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=["dev", "proof"], default="dev", dest="crowd")
    ap.add_argument("--real", action="store_true", help="the real models on Bedrock (costs money)")
    ap.add_argument("--model", choices=["honest", "tricked"], default="honest", help="the offline drafter")
    ap.add_argument("--max-usd", type=float, default=0.20, help="stop a real run at this spend")
    ap.add_argument("--out", type=Path, help="write the whole result here (JSON)")
    args = ap.parse_args(argv)
    crowd, sha256 = load_crowd(args.crowd)
    bill: Callable[[], tuple[float, int]] | None = None
    if args.real:
        if args.crowd == "proof":
            check_sealed(sha256)
        models, bill = real_models(args.max_usd)
    else:
        models = offline_models(crowd, honest=args.model == "honest")
    with tempfile.TemporaryDirectory() as folder:
        stage = make_stage(crowd, models, Path(folder))
        result = play(stage, progress=lambda line: print(line, flush=True))
        paper = stage.job.blobs.get("git/learned_names.yaml") or b""
        result["git_copy"] = paper.decode("utf-8")
        result["owner_files"] = {key: stage.job.blobs.get(key).decode("utf-8")
                                 for key in stage.job.blobs.keys("owner/")}
    cost, calls = bill() if bill else (0.0, 0)
    result = {"crowd": args.crowd, "crowd_sha256": sha256, "invented": True,
              "models": "real" if args.real else f"offline, {args.model} drafter",
              "ran_at": datetime.now(UTC).isoformat(timespec="seconds"), "cost_usd": cost,
              "model_calls": calls, "checks": judge(result), **result}
    show(result)
    print(f"cost ${cost:.4f}, {calls} model calls")
    if args.out:
        args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", "utf-8", newline="\n")
    if not args.real and args.model == "tricked":
        good = only_a_model_stops(result, crowd)
        print("code alone stopped every false word it can stop" if good else "CODE LET A FALSE WORD LIVE")
        return 0 if good else 1
    return 0 if result["checks"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
