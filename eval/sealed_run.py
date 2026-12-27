"""The one run of a sealed set: nothing is lost, nothing is asked twice (ADR-0048).

**The rule, written down before the run (28 Dec 2026):**

1. A sealed set runs once. The start is noted in ``<name>.once`` before the first question.
2. Every answer is written to ``<name>.answers.jsonl`` the moment it comes: one line for each check of each
   text. An interruption loses nothing.
3. An interrupted run may go on (``--continue``), but only with what has no answer yet. **A text that has an
   answer is never asked again**, whatever the answer was.
4. A service error is no answer. Items with one are listed apart, get no score, and can be read later. As
   long as one is left, the run says neither PASS nor FAIL.
5. It goes on only with the same file and the same screen: question, model, guardrail and reading rules.
6. When every item has a result the run is finished, for good.

Both files are committed with the result, so anybody can check this afterwards.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any


class NotAllowed(ValueError):
    """The run may not start, or may not go on. Nothing was asked."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _append(path: Path, note: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(note, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


class AnswerLog:
    """The answers on disk, one line each. It is the screen's verdict store: what is in it is not paid
    for, and not asked, a second time."""

    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, Lock()
        self.answers: dict[str, dict[str, Any]] = {}
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
        whole = [line for line in lines if line.endswith("\n")]
        if len(whole) < len(lines):                    # cut off while it was written: that is no answer
            path.write_text("".join(whole), encoding="utf-8", newline="\n")
        for line in whole:
            note = json.loads(line)
            self.answers[note["key"]] = note["answer"]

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
        lines = once.read_text(encoding="utf-8").splitlines() if once.exists() else []
        self.notes: list[dict[str, Any]] = [json.loads(line) for line in lines]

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
            raise NotAllowed(f"the sealed run was interrupted ({self.once.name}). Add --continue: it asks "
                             "only what has no answer yet")
        if go_on and not self.notes:
            raise NotAllowed("there is no interrupted run to go on with")

    def begin(self, what: dict[str, str]) -> AnswerLog:
        """Note the start, or that it goes on. ``what`` names the file and the screen: it must not change."""
        if self.notes:
            before = self.notes[0]
            changed = [key for key, value in what.items() if before.get(key) != value]
            if changed:
                raise NotAllowed(f"the run was started with another {' and another '.join(changed)}")
        else:
            with self.once.open("x", encoding="utf-8"):     # "x": a second start at the same time fails
                pass
        self._note({"event": "continued" if self.notes else "started", **what})
        return AnswerLog(self.answers_file)

    def finish(self) -> None:
        self._note({"event": "finished"})

    def _note(self, note: dict[str, Any]) -> None:
        note = {**note, "at": _now()}
        _append(self.once, note)
        self.notes.append(note)
