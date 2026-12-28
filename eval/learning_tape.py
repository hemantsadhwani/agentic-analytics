"""Every paid reply of a run, kept the moment it comes: an interrupted run goes on and pays nothing twice.

A run that waits for a person can take hours. When it dies, ``--continue`` plays it again from the first
month: the crowd, the clock and the job are code and do the same again, and each question to a model gets its
kept reply from this file. Only after the last kept reply is a model asked again. The person's own answers
are kept in a file of their own (``learning_owner.py``).

**Two limits.** A reply that was on its way when the process died is not in the file: that one question is
asked again. And if the second play asks something that the first did not, while kept replies are left, it
stops before anything is paid (``NotTheSamePlay``).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from agentic_reporting.providers.base import LLMResponse


def write_whole(path: Path, text: str) -> None:
    """The old file or the new one, never half of one: written beside it, then put in its place."""
    part = path.with_name(path.name + ".part")
    with part.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(part, path)


class NotTheSamePlay(SystemExit):
    """The run that goes on does not ask what it asked before. Nothing was paid."""


class Tape:
    """``path``: the file; with None nothing is kept, and the run cannot go on."""

    def __init__(self, path: Path | None, go_on: bool = False) -> None:
        self.path, self._lock = path, Lock()
        self._kept: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        self.left = 0                                  # kept replies that were not given again yet
        if path is not None and go_on:
            self._read(path)
        elif path is not None:
            path.write_text("", "utf-8")

    def _read(self, path: Path) -> None:
        if not path.exists():
            raise SystemExit(f"{path.name} is not there: no run can go on")
        *whole, cut_off = path.read_text("utf-8").split("\n")
        if cut_off:                                    # it was being written when the process died
            write_whole(path, "".join(f"{line}\n" for line in whole))
        for line in whole:
            note = json.loads(line)
            self._kept[note["key"]].append(note["body"])
        self.left = len(whole)

    def once(self, key: str, ask: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """The kept reply to this question, or a new one, kept before anybody sees it. The same question
        asked twice in one run has two replies, in their order."""
        with self._lock:
            if self._kept[key]:
                self.left -= 1
                return self._kept[key].popleft()
            if self.left:
                raise NotTheSamePlay(f"the run does not go on as it began: {self.left} kept replies were not "
                                     "asked for. Nothing was paid now")
        body = ask()
        if self.path is None:
            return body
        with self._lock, self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps({"key": key, "body": body}) + "\n")
            file.flush()
            os.fsync(file.fileno())
        return body


def _key(role: str, asked: Any) -> str:
    return hashlib.sha256(repr([role, asked]).encode()).hexdigest()


@dataclass
class TapedModel:
    """A model that writes. A reply that did not fit its type is kept too: it was paid."""

    provider: Any
    tape: Tape
    role: str

    @property
    def name(self) -> str:
        return self.provider.name

    @property
    def model(self) -> str:
        return self.provider.model

    def complete(self, **call: Any) -> LLMResponse:
        schema = call.get("schema")

        def ask() -> dict[str, Any]:
            try:
                return {"reply": self.provider.complete(**call).model_dump(mode="json")}
            except ValueError as error:
                return {"unusable": str(error)}
        asked = [self.model, call["system"], call["messages"], str(schema)]
        body = self.tape.once(_key(self.role, asked), ask)
        if "unusable" in body:
            raise ValueError(body["unusable"])
        reply = LLMResponse(**body["reply"])
        if schema is None or reply.parsed is None:
            return reply
        return reply.model_copy(update={"parsed": schema.model_validate(reply.parsed)})


class TapedEmbedder:
    """The model that turns texts into vectors. Its cost is counted again in the second play, as it was."""

    def __init__(self, embedder: Any, tape: Tape) -> None:
        self.embedder, self.tape, self.cost_usd = embedder, tape, 0.0

    def __getattr__(self, name: str) -> Any:                        # its name and its size
        return getattr(self.__dict__["embedder"], name)

    def embed(self, texts: list[str], kind: Any) -> list[list[float]]:
        return self.embed_with_cost(texts, kind)[0]

    def embed_with_cost(self, texts: list[str], kind: Any) -> tuple[list[list[float]], float]:
        def ask() -> dict[str, Any]:
            vectors, cost = self.embedder.embed_with_cost(texts, kind)
            return {"vectors": vectors, "cost": cost}
        body = self.tape.once(_key("embedder", [texts, str(kind)]), ask)
        self.cost_usd += body["cost"]
        return body["vectors"], body["cost"]


def refuse_a_random_order() -> None:
    """Python gives a set of words another order in every process, unless this is fixed. A run that goes on
    must build every prompt letter by letter as before."""
    if sys.flags.hash_randomization:
        raise SystemExit("set PYTHONHASHSEED=0 for this command: only then can the run go on after a stop")
