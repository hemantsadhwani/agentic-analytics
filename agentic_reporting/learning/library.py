"""Where the versions of the learned names live, and which one is live.

    versions/000004.json    one version, written once and never changed
    live.json               the pointer: {"version": 4, "moves": [...]}. Going back is this one number.
    held.json               words a person took back: the loop never releases them again by itself

A folder on a laptop, S3 in the cloud (``blobs.py``).

**Nothing is released twice.** A version carries the name of the run that made it, and every move of
the pointer carries who made it. A release step that is repeated finds its own version, or its own
move, and does nothing. Two runs at once: a version file is written only if its number is free, and
the pointer moves only if nobody moved it since the run began. The loser stops (``Superseded``); no
word is lost, because the records it read are still there for the next run.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning.names import NOTHING_LEARNED, LearnedName, NamesVersion

log = logging.getLogger(__name__)
LIVE, HELD, VERSIONS = "live.json", "held.json", "versions/"
JSON = "application/json"
MAX_MOVES = 500                    # of the pointer's history, the newest are kept
TRIES = 5


class Superseded(RuntimeError):
    """Somebody else released or rolled back meanwhile. Not retried: the next run starts afresh."""


class Move(BaseModel):
    """One move of the pointer: every lesson has a date, a reason and a way back."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    to: int
    was: int
    by: str
    day: str
    why: str


class Pointer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: int = 0
    moves: tuple[Move, ...] = ()


class Held(BaseModel):
    """A word a person took back in one place."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    country: str | None
    day: str
    why: str


def _bytes(value: Any) -> bytes:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _file_of(version: int) -> str:
    return f"{VERSIONS}{version:06d}.json"


class Library:
    def __init__(self, blobs: BlobStore) -> None:
        self.blobs = blobs

    # --- reading ---------------------------------------------------------------------------------
    def pointer(self) -> Pointer:
        return self._pointer()[0]

    def _pointer(self) -> tuple[Pointer, bytes | None]:
        raw = self.blobs.get(LIVE)
        return (Pointer.model_validate_json(raw) if raw else Pointer()), raw

    def version(self, number: int) -> NamesVersion:
        if number == 0:
            return NOTHING_LEARNED
        raw = self.blobs.get(_file_of(number))
        if raw is None:
            raise ValueError(f"there is no version {number} of the learned names")
        return NamesVersion.model_validate_json(raw)

    def numbers(self) -> list[int]:
        """Every version there is, oldest first (0, the empty one, is always there)."""
        files = self.blobs.keys(VERSIONS)
        return [0, *sorted(int(key.removeprefix(VERSIONS).removesuffix(".json")) for key in files)]

    def live(self) -> NamesVersion:
        return self.version(self.pointer().version)

    def held(self) -> list[Held]:
        raw = self.blobs.get(HELD)
        return [Held.model_validate(item) for item in json.loads(raw)] if raw else []

    # --- releasing -------------------------------------------------------------------------------
    def release(self, new: NamesVersion) -> int:
        """Store ``new`` under the next free number and make it live. Safe to repeat: the same
        ``run`` releases once. ``new.version`` is ignored; ``new.based_on`` must still be live."""
        pointer, _ = self._pointer()
        done = next((move for move in pointer.moves if move.by == new.run), None)
        if done is not None:
            return done.to
        if pointer.version != new.based_on:
            raise Superseded(f"version {pointer.version} is live, this run began at {new.based_on}")
        number = self._stored_by(new.run) or self._store(new)
        self._move(Move(to=number, was=new.based_on, by=new.run, day=new.day, why=new.why))
        return number

    def _stored_by(self, run: str) -> int | None:
        """The version a dead attempt of the same run left behind, if any."""
        return next((n for n in reversed(self.numbers()) if n and self.version(n).run == run), None)

    def _store(self, new: NamesVersion) -> int:
        for _ in range(TRIES):
            number = self.numbers()[-1] + 1
            body = new.model_copy(update={"version": number}).model_dump(mode="json")
            if self.blobs.put_new(_file_of(number), _bytes(body), JSON):
                return number
        raise Superseded("other runs keep taking the next version number")

    def _move(self, move: Move) -> None:
        pointer, raw = self._pointer()
        if pointer.version != move.was:
            raise Superseded(f"version {pointer.version} is live, not {move.was}")
        moved = Pointer(version=move.to, moves=(*pointer.moves, move)[-MAX_MOVES:])
        if not self.blobs.replace(LIVE, _bytes(moved.model_dump(mode="json")), JSON, raw):
            raise Superseded("the pointer moved while this version was being released")

    # --- going back ------------------------------------------------------------------------------
    def roll_back(self, to: int, *, by: str, day: str, why: str) -> None:
        """Make version ``to`` live again. The names this takes away are held first, so the next run
        does not bring them back; names it brings back are held no longer."""
        live, target = self.live(), self.version(to)
        if live.version == target.version:
            return
        kept = {(name.place, name.target) for name in target.names}
        gone = [name for name in live.names if (name.place, name.target) not in kept]
        self._change_held(add=gone, remove=target.names, day=day, why=why)
        self._move(Move(to=to, was=live.version, by=by, day=day, why=why))

    def take_back(self, word: str, country: str | None, *, by: str, day: str, why: str) -> int:
        """Take one word out in one place: a new version without it. Returns the live version."""
        live = self.live()
        name = live.at(word, country)
        if name is None:
            raise ValueError(f"'{word}' is not a learned name in {country or 'every country'}")
        self._change_held(add=[name], remove=[], day=day, why=why)
        rest = tuple(other for other in live.names if other != name)
        run = f"{by}-{live.version}-{word.replace(' ', '_')}"
        return self.release(NamesVersion(version=0, run=run, day=day, based_on=live.version, why=why,
                                         names=rest))

    def hold(self, names: Iterable[LearnedName], *, day: str, why: str) -> None:
        self._change_held(add=names, remove=[], day=day, why=why)

    def _change_held(self, *, add: Iterable[LearnedName], remove: Iterable[LearnedName], day: str,
                     why: str) -> None:
        added = {name.place: Held(word=name.word, country=name.country, day=day, why=why) for name in add}
        removed = {name.place for name in remove}
        if not added and not removed:
            return
        for _ in range(TRIES):
            raw = self.blobs.get(HELD)
            held = {(item.word, item.country): item for item in self.held()}
            wanted = {place: item for place, item in {**added, **held}.items() if place not in removed}
            if wanted == held:
                return
            items = sorted(wanted.values(), key=lambda item: (item.word, item.country or ""))
            if self.blobs.replace(HELD, _bytes([i.model_dump(mode="json") for i in items]), JSON, raw):
                return
        raise Superseded("the list of held words keeps changing")


class LiveNames:
    """The live version as the running app sees it: read again at most every ``keep_seconds``. When
    the store cannot be read, the last version read stays; an answer never waits for a word."""

    def __init__(self, library: Library, keep_seconds: float = 60.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.library, self.keep_seconds, self.clock = library, keep_seconds, clock
        self._names = NOTHING_LEARNED
        self._read_at: float | None = None
        self._lock = threading.Lock()

    def current(self) -> NamesVersion:
        with self._lock:
            now = self.clock()
            if self._read_at is None or now - self._read_at >= self.keep_seconds:
                self._read_at = now
                self._refresh()
            return self._names

    def _refresh(self) -> None:
        try:
            number = self.library.pointer().version
            if number != self._names.version:
                self._names = self.library.version(number)
        except Exception as error:  # noqa: BLE001  any store failure: keep the names already read
            log.warning("learned names not read, version %s stays: %s", self._names.version,
                        type(error).__name__)
