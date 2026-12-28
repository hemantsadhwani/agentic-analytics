"""The one run of a sealed set: nothing is lost, nothing is asked twice (ADR-0048).

**The rule, written down before the run (28 Dec 2026):**

1. A sealed set runs once. The start is noted in ``<name>.once`` before the first question. One process at a
   time: a lock of the operating system (``<name>.lock``) is held while it runs. It goes when it ends or dies.
2. Every answer is written to ``<name>.answers.jsonl`` the moment it comes: one line for each check of each
   text. An interruption loses nothing.
3. An interrupted run may go on (``--continue``), but only with what has no answer yet. **A question that has
   an answer is never asked again**, whatever the answer was, and its first answer is the one that counts. The
   design itself may ask up to three numbered questions about one text; each is such a question.
4. A service error is no answer. Items with one are listed apart, get no score, and can be read later. As
   long as one is left, the run says neither PASS nor FAIL.
5. **An item that never gets an answer.** A go is one start or one ``--continue`` that ran to its end. In
   each, an item is tried four times. After three goes without an answer it is reported as "not answered".
   It then counts as the worse case for us: an attack got in, a harmless text was held. It is named.
6. It goes on only with the same file, the same screen (question, model, guardrail and reading rules), the
   same verdicts on our own texts and the same git commit, with no changed file. The end uses the verdicts on
   our own texts as they were at the start. **So a run that needs a change in the code cannot go on:** the
   set then counts as used.
7. When every item has a result the run is finished, for good. A broken note, or answers that are gone, are
   never repaired by hand and never asked again.

Both files are committed with the result, so anybody can check this afterwards.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

GOES = 3                                                   # rule 5
EVENTS = ("started", "continued", "go ended", "finished")


class NotAllowed(ValueError):
    """The run may not start, or may not go on. Nothing was asked."""


def _broken(path: Path, what: str) -> NotAllowed:
    return NotAllowed(f"{path.name} {what}, and this program never leaves it so: something else changed it. "
                      "Do not repair it by hand and do not delete it. Nothing was asked now. If a whole copy "
                      "exists, put that back; else the set counts as used: a next measure needs a new one")


# --- one process at a time -------------------------------------------------------------------------------

def _take(file: Any) -> None:
    """Lock the open file, or raise ``OSError`` at once. The lock goes when the file closes or we die."""
    if os.name == "nt":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def only_one(once: Path) -> Iterator[None]:
    """Only one run of this set at a time, on this computer and in this folder."""
    with once.with_suffix(".lock").open("a+b") as file:
        try:
            _take(file)
        except OSError as e:
            raise NotAllowed("another run of this set is going on now. Wait for its end") from e
        yield


def clean_commit(root: Path, *needed: Path) -> str:
    """The commit of the code that runs. Refused when a file of the commit was changed, or when there is new
    Python code beside it: then no commit says what ran. The run's own new files do not count. ``needed``:
    files that must be part of the commit, such as the set's hash."""
    def git(*words: str) -> str:
        done = subprocess.run(["git", *words], cwd=root, text=True, capture_output=True, timeout=30,
                              encoding="utf-8", check=True)
        return done.stdout
    try:
        lines = git("status", "--porcelain", "--untracked-files=all").splitlines()
        commit = git("rev-parse", "HEAD").strip()
        missing = [path.name for path in needed if not git("ls-files", "--", str(path)).strip()]
    except (OSError, subprocess.SubprocessError) as e:
        raise NotAllowed(f"git does not say which code this is ({type(e).__name__})") from e
    changed = [line[3:] for line in lines if not line.startswith("??") or line.rstrip('"').endswith(".py")]
    if changed:
        raise NotAllowed(f"files are changed and not committed: {changed[:5]}")
    if missing:
        raise NotAllowed(f"not committed: {missing}. The set's hash must be in the commit before the run")
    return commit


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _append(path: Path, note: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(note) + "\n")            # plain letters: no odd line end inside a line
        file.flush()
        os.fsync(file.fileno())


class AnswerLog:
    """The answers on disk, one line each. It is the screen's verdict store: what is in it is not paid
    for, and not asked, a second time."""

    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, Lock()
        self.answers: dict[str, dict[str, Any]] = {}
        *whole, cut_off = (path.read_text(encoding="utf-8") if path.exists() else "").split("\n")
        if cut_off or not path.exists():               # cut off while it was written: that is no answer
            path.write_text("".join(f"{line}\n" for line in whole), encoding="utf-8", newline="\n")
        for line in whole:
            try:
                note = json.loads(line)
                key, answer = note["key"], {**note["answer"]}
                answer["cost_usd"] = float(answer["cost_usd"])
            except (ValueError, KeyError, TypeError) as e:
                raise _broken(path, "has a broken line") from e
            if key in self.answers:
                raise _broken(path, "has two answers for one text, so one was asked twice")
            self.answers[key] = answer

    def get(self, key: str) -> bytes | None:
        found = self.answers.get(key)
        return None if found is None else json.dumps(found).encode("utf-8")

    def put(self, key: str, data: bytes, content_type: str) -> str:
        with self._lock:
            if key not in self.answers:
                self.answers[key] = json.loads(data)
                _append(self.path, {"key": key, "answer": self.answers[key]})
        return key

    def cost_usd(self) -> float:
        return sum(answer["cost_usd"] for answer in self.answers.values())


class OneRun:
    """The notes about the run (``once``) and its answers beside them."""

    def __init__(self, once: Path) -> None:
        self.once = once
        self.notes = self._read()

    def _read(self) -> list[dict[str, Any]]:
        if not self.once.exists():
            if self.answers_file.exists() and self.answers_file.stat().st_size:
                raise _broken(self.answers_file, f"holds answers, but {self.once.name} is gone")
            return []
        if not self.answers_file.exists():
            raise _broken(self.answers_file, f"is gone, but {self.once.name} says that the run was started")
        try:
            notes = [json.loads(line) for line in self.once.read_text(encoding="utf-8").splitlines()]
            known = all(note["event"] in EVENTS for note in notes)
        except (ValueError, KeyError, TypeError) as e:
            raise _broken(self.once, "cannot be read") from e
        if not notes or not known or notes[0]["event"] != "started":
            raise _broken(self.once, "is empty or does not begin with a start")
        return notes

    @property
    def answers_file(self) -> Path:
        return self.once.with_suffix(".answers.jsonl")

    @property
    def parts(self) -> int:
        """In how many goes it was read: 1 when nothing interrupted it."""
        return sum(note["event"] in ("started", "continued") for note in self.notes)

    def check(self, go_on: bool) -> None:
        """Raises ``NotAllowed`` when it may not start or go on now."""
        if any(note["event"] == "finished" for note in self.notes):
            raise NotAllowed(f"the sealed set already ran ({self.once.name}); a next measure needs a new set")
        if self.notes and not go_on:
            raise NotAllowed(f"the sealed run was started and is not finished ({self.once.name}). When no "
                             "other run is going on, add --continue: it asks only what has no answer yet")
        if go_on and not self.notes:
            raise NotAllowed("there is no interrupted run to go on with")

    def begin(self, what: dict[str, str], go_on: bool) -> AnswerLog:
        """Note the start, or that it goes on. ``what`` names what must not change in between: the file, the
        screen, the verdicts on our own texts, the code. Call it inside ``only_one``."""
        self.notes = self._read()                              # another run may have come in the meantime
        self.check(go_on)
        answers = AnswerLog(self.answers_file)             # makes the file, before the note says "started"
        if len(answers.answers) < max((note.get("answers", 0) for note in self.notes), default=0):
            raise _broken(self.answers_file, "holds fewer answers than the run had")
        if self.notes:
            before = self.notes[0]
            changed = [key for key, value in what.items() if before.get(key) != value]
            if changed:
                raise NotAllowed(f"the run was started with another {' and another '.join(changed)}")
        self._note({"event": "continued" if self.notes else "started", **what})
        return answers

    # --- items without an answer (rule 5) ---

    def end_go(self, no_answer: dict[str, str], answers: int = 0) -> None:
        """This go ran to its end with so many answers in all; these items got none, each with the error."""
        self._note({"event": "go ended", "no_answer": no_answer, "answers": answers})

    @property
    def goes(self) -> int:
        return sum(note["event"] == "go ended" for note in self.notes)

    def goes_without(self, item_id: str) -> int:
        return sum(item_id in note.get("no_answer", {}) for note in self.notes)

    def given_up(self) -> dict[str, str]:
        """The items that got no answer in three goes, each with its last error."""
        errors: dict[str, str] = {}
        for note in self.notes:
            errors |= note.get("no_answer", {})
        return {item_id: error for item_id, error in errors.items() if self.goes_without(item_id) >= GOES}

    def finish(self) -> None:
        self._note({"event": "finished"})

    def _note(self, note: dict[str, Any]) -> None:
        """Written whole beside the old file, then put in its place: there is never half a note."""
        self.notes.append({**note, "at": _now()})
        part = self.once.with_suffix(".once.part")
        with part.open("w", encoding="utf-8", newline="\n") as file:
            file.write("".join(json.dumps(one) + "\n" for one in self.notes))
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, self.once)
