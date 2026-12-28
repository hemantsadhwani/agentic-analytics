"""A sealed word list: which file is the right one, may it run, and what will it cost? No model here.

A sealed list is written by somebody who does not build the loop. Only its hash is committed, so nobody
can change it, or tune the code to it. It runs once on the real models (``learning_real.py``):

    python -m eval.learning_eval --set proof2 --file PATH --dry-run      # free: hash and shape only
    AWS_PROFILE=agentic python -m eval.learning_eval --set proof2 --file PATH --real --max-usd 0.25 \\
        --out eval/results/learning_proof2.json

**When a run may be repeated**, fixed before the run: never after a full result, passed or failed, and never
after it stopped at its spending cap. The third proof may only GO ON (``--continue``) after the process died,
after Ctrl+C or after a service that was away, and only with the same code: every reply and every answer of
the owner until then is used again (``learning_tape.py``), so nobody gets a second try. The older rule, for a
run without that: from the start again, and only after a service that was away.
``eval/results/learning_<list>.once`` holds the start and the end of every run.

Nothing here prints a word of a sealed list, not even in an error.

**The first two lists are used up, and both runs FAILED** (ADR-0046). They are in the repository now and may
be played offline. The third list ran on 28 Dec 2026 and FAILED too. Only its hash is here;
its conditions are in ``learning_proof3.py``. ``proof4``, a new list with the same
conditions, reached its cap: NO RESULT, and it is used up. A further proof needs a new list, a new name here,
and conditions fixed before.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting.learning.targets import phrase, vocabulary_of
from eval.learning_crowd import DB

CROWDS = Path(__file__).resolve().parent / "datasets" / "learning"
RESULTS = Path(__file__).resolve().parent / "results"
ROOT = Path(__file__).resolve().parent.parent
SEALED = ("proof", "proof2", "proof3", "proof4")    # these run once on the real models; all have run
BOTH_FAILED = ("On the real models both proofs FAILED: 0 of 10 true words learned (27 Dec 2026), and\n"
               "FAILED: 5 of 10 true words learned, with 2 false words live (28 Dec 2026).")
CODE = ("agentic_reporting", "specs", "samples", "eval/*.py", "eval/*.html", "eval/datasets/golden")
USD_PER_CALL = 0.0005                     # measured on the development crowd, rounded up
CALLS_BESIDE_THE_CROWD = 120              # the test set, the documents, the drafts, the roll back
CALLS_A_WORD = 2                          # a person's answer, and a draft of a longer phrase with it
CALLS_PER_TRUE_WORD = 6                   # the paid test: one question and its known form, three tries


def file_of(name: str, given: Path | None) -> Path:
    file = given or CROWDS / f"crowd_{name}.json"
    if given is None and not file.exists():
        raise SystemExit(f"--set {name} needs --file: that list is not in the repository before its run")
    return file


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


def problems_of(crowd: dict[str, Any], words_of_each_kind: int | None = None) -> list[str]:
    """Why the run could not play this list; empty when it can. ``words_of_each_kind``: how many true
    words, and how many false ones, a sealed list must have."""
    missing = [f"no '{field}'" for field in ("starts", "person_key", "people", "words") if field not in crowd]
    if missing:
        return missing
    people = {person["id"] for person in crowd["people"]}
    found = [f"word {number}: {problem}" for number, word in enumerate(crowd["words"], start=1)
             for problem in _word_problems(word, people)]
    ids = [word.get("id") for word in crowd["words"]]
    if len(set(ids)) != len(ids):
        found.append("two words have the same id")
    true = sum(word.get("true") is True for word in crowd["words"])
    kinds = {true, len(ids) - true}
    if words_of_each_kind is not None and kinds != {words_of_each_kind}:
        found.append(f"it has {true} true and {len(ids) - true} false words, "
                     f"not {words_of_each_kind} of each")
    return found


def size_of(crowd: dict[str, Any]) -> dict[str, Any]:
    """Numbers only, and what a real run costs at most. A question asked again costs nothing. How many words
    are true or false is not said: the person who will answer may be looking. So the cost counts each word as
    a true one."""
    words = crowd["words"]
    texts = {ask.replace("{word}", typed) for word in words for ask in word["ask"]
             for typed in [word["word"], *word.get("typed", {}).values()]}
    texts |= {text for word in words for text in [*word["then"], *word.get("dissent", {}).values()]}
    calls = len(texts) + CALLS_BESIDE_THE_CROWD + (CALLS_PER_TRUE_WORD + CALLS_A_WORD) * len(words)
    return {"people": len(crowd["people"]), "words": len(words), "different_questions": len(texts),
            "model_calls_at_most": calls, "usd_at_most": round(calls * USD_PER_CALL, 2)}


def once_file(name: str) -> Path:
    return RESULTS / f"learning_{name}.once"


def _runs(name: str) -> list[dict[str, Any]]:
    """What happened to this list so far. A file of the first harness is one line of plain text: a run."""
    if not once_file(name).exists():
        return []
    lines = [line for line in once_file(name).read_text("utf-8").splitlines() if line.strip()]
    return [json.loads(line) if line.startswith("{") else {"event": "start", "note": line} for line in lines]


def may_run(name: str) -> bool:
    """Never run, or ended with no result because a service was away and the code is still the same."""
    runs = _runs(name)
    if not runs:
        return True
    last = runs[-1]
    return last["event"] == "end" and last["may_be_repeated"] and _same_code(last["commit"])


def may_go_on(name: str) -> bool:
    """The process died, somebody stopped it, or a service was away; and the code is still the same."""
    if not (runs := _runs(name)) or "commit" not in runs[-1]:         # the first harness noted no commit
        return False
    last = runs[-1]
    return (last["event"] != "end" or last.get("may_go_on", False)) and _same_code(last["commit"])


def _same_code(before: str) -> bool:
    return _git("diff", "--quiet", before, "HEAD", "--", *CODE) is not None


def refuse_a_second_run(name: str, go_on: bool = False) -> None:
    if go_on and not may_go_on(name):
        raise SystemExit(f"there is no interrupted run of this list that can go on: {_runs(name)[-1:]}")
    if not go_on and may_go_on(name) and not may_run(name):
        raise SystemExit("a run of this list was interrupted: it can only go on, with --continue")
    if not go_on and not may_run(name):
        raise SystemExit(f"this list has been run already, and may not run again: {_runs(name)[-1]}")


def _note(name: str, event: dict[str, Any]) -> None:
    when = datetime.now(UTC).isoformat(timespec="seconds")
    with once_file(name).open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps({"at": when, **event, "commit": commit()["commit"]}) + "\n")
        file.flush()
        os.fsync(file.fileno())


def note_start(name: str, sha256: str, go_on: bool = False) -> None:
    """From here on the list counts as used."""
    _note(name, {"event": "goes on" if go_on else "start", "sha256": sha256})


def note_end(name: str, outcome: str, may_be_repeated: bool, may_go_on: bool = False) -> None:
    _note(name, {"event": "end", "outcome": outcome, "may_be_repeated": may_be_repeated,
                 "may_go_on": may_go_on})


@contextmanager
def only_one_run(name: str) -> Iterator[None]:
    """A lock of the operating system: it ends with the process, however that ends."""
    with (RESULTS / f"learning_{name}.lock").open("a+b") as file:
        try:
            _lock(file)
        except OSError as error:
            raise SystemExit(f"another run of '{name}' is going on: nothing was started") from error
        yield


def _lock(file: Any) -> None:
    file.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _git(*args: str) -> str | None:
    """What git says; None when it says no."""
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return done.stdout.strip() if done.returncode == 0 else None


def refuse_changed_code() -> None:
    """The result names a commit, so the code that runs must be that commit."""
    changed = _git("status", "--porcelain", "--", *CODE)
    if changed is None or changed:
        raise SystemExit("commit the code first: a sealed list runs on a clean commit, and files differ")


def commit() -> dict[str, Any]:
    """The code that ran: its commit, and whether files were changed since."""
    return {"commit": _git("rev-parse", "HEAD") or "unknown",
            "changed_since": bool(_git("status", "--porcelain", "--untracked-files=no"))}


def check_sign_in() -> None:
    """A sign-in that has run out must not spend the one run."""
    import boto3
    boto3.client("sts").get_caller_identity()
