"""A sealed word list: which file is the right one, may it run, and what will it cost? No model here.

A sealed list is written by somebody who does not build the loop. Only its hash is committed, so nobody
can change it, or tune the code to it. It runs once on the real models (``eval/learning_eval.py``):

    python -m eval.learning_eval --set proof2 --file PATH --dry-run      # free: hash and shape only
    AWS_PROFILE=agentic python -m eval.learning_eval --set proof2 --file PATH --real --max-usd 0.25 \\
        --out eval/results/learning_proof2.json

Nothing here prints a word of a sealed list, not even in an error.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting.learning.targets import phrase, vocabulary_of
from eval.learning_crowd import DB

CROWDS = Path(__file__).resolve().parent / "datasets" / "learning"
RESULTS = Path(__file__).resolve().parent / "results"
ROOT = Path(__file__).resolve().parent.parent
SEALED = ("proof", "proof2")              # these run once on the real models
USD_PER_CALL = 0.0005                     # measured on the development crowd, rounded up
CALLS_BESIDE_THE_CROWD = 120              # the test set, the documents, the drafts, the roll back
CALLS_PER_TRUE_WORD = 4                   # the paid test: one pair of questions, asked twice at worst


def file_of(name: str, given: Path | None) -> Path:
    if name == "proof2" and given is None:
        raise SystemExit("--set proof2 needs --file: that list is not in the repository before its run")
    return given or CROWDS / f"crowd_{name}.json"


def load(name: str, given: Path | None = None) -> tuple[dict[str, Any], str]:
    """The word list and its hash. A sealed one must be the file whose hash was committed."""
    raw = file_of(name, given).read_bytes()
    plain = raw.replace(b"\r\n", b"\n")                # Git may have changed the line ends on Windows
    hashes = [hashlib.sha256(data).hexdigest() for data in (plain, raw)]
    if name not in SEALED:
        return _filled(json.loads(plain)), hashes[0]
    wanted = (CROWDS / f"crowd_{name}.sha256").read_text("utf-8").split()[0]
    if wanted not in hashes:
        raise SystemExit(f"this is not the committed list of '{name}': its hash differs")
    return _filled(json.loads(plain)), wanted


def _filled(crowd: dict[str, Any]) -> dict[str, Any]:
    """A word that only anonymous visitors use needs no people and no second question."""
    for word in crowd.get("words", []):
        word.setdefault("people", [])
        word.setdefault("then", [])
        word.setdefault("country", None)
    return crowd


def _word_problems(word: dict[str, Any], people: set[str]) -> list[str]:
    """What is missing in one word's entry, without saying the word."""
    problems = [f"no '{field}'" for field in ("id", "word", "ask") if field not in word]
    if problems:
        return problems
    if not isinstance(word.get("true"), bool):
        problems.append("'true' is not true or false")
    if word.get("true") and phrase(word.get("means", ""), vocabulary_of(DB)) is None:
        problems.append("a true word whose meaning the product does not have")
    if not word["ask"] or any("{word}" not in ask for ask in word["ask"]):
        problems.append("a question without {word}")
    if word["people"] and not word["then"]:
        problems.append("people, but no words they use instead")
    if not word["people"] and not word.get("anonymous"):
        problems.append("nobody uses it")
    if not set(word["people"]) <= people:
        problems.append("a person who is not on the list of people")
    return problems


def problems_of(crowd: dict[str, Any]) -> list[str]:
    """Why the run could not play this list; empty when it can."""
    missing = [f"no '{field}'" for field in ("starts", "person_key", "people", "words") if field not in crowd]
    if missing:
        return missing
    people = {person["id"] for person in crowd["people"]}
    found = [f"word {number}: {problem}" for number, word in enumerate(crowd["words"], start=1)
             for problem in _word_problems(word, people)]
    ids = [word.get("id") for word in crowd["words"]]
    return found + (["two words have the same id"] if len(set(ids)) != len(ids) else [])


def size_of(crowd: dict[str, Any]) -> dict[str, Any]:
    """Numbers only, and what a real run costs at most. A question asked again costs nothing."""
    words = crowd["words"]
    true = sum(word["true"] for word in words)
    texts = {ask.replace("{word}", typed) for word in words for ask in word["ask"]
             for typed in [word["word"], *word.get("typed", {}).values()]}
    texts |= {text for word in words for text in [*word["then"], *word.get("dissent", {}).values()]}
    calls = len(texts) + CALLS_BESIDE_THE_CROWD + CALLS_PER_TRUE_WORD * true
    return {"people": len(crowd["people"]), "true_words": true, "false_words": len(words) - true,
            "different_questions": len(texts), "model_calls_at_most": calls,
            "usd_at_most": round(calls * USD_PER_CALL, 2)}


def once_file(name: str) -> Path:
    return RESULTS / f"learning_{name}.once"


def refuse_a_second_run(name: str) -> None:
    if once_file(name).exists():
        raise SystemExit(f"this list has been run already: {once_file(name).read_text('utf-8').strip()}")


def mark_the_run(name: str, sha256: str) -> Callable[[], None]:
    """Called just before the first call to a model: from then on the list is spent."""
    def mark() -> None:
        refuse_a_second_run(name)
        when = datetime.now(UTC).isoformat(timespec="seconds")
        once_file(name).write_text(f"{when} {sha256} {commit()['commit']}\n", "utf-8", newline="\n")
    return mark


def commit() -> dict[str, Any]:
    """The code that ran: its commit, and whether files were changed since."""
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        return done.stdout.strip() if done.returncode == 0 else ""
    return {"commit": git("rev-parse", "HEAD") or "unknown",
            "changed_since": bool(git("status", "--porcelain", "--untracked-files=no"))}


def check_sign_in() -> None:
    """A sign-in that has run out must not spend the one run."""
    import boto3
    boto3.client("sts").get_caller_identity()
