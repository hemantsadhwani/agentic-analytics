"""Where the versions of the learned names live, and which one is live.

    versions/000004.json    one version, written once and never changed
    live.json               the pointer: {"version": 4, "moves": [...]}. Going back is this one number.
    held.json               words that were taken back, or rolled back to a smaller stage: the loop
                            never releases or widens them again by itself
    refused.json            words the owner said no to, in every spelling, for good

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
import uuid
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning.names import NOTHING_LEARNED, LearnedName, NamesVersion
from agentic_reporting.learning.words import bare, word_key

log = logging.getLogger(__name__)
LIVE, HELD, REFUSED, VERSIONS = "live.json", "held.json", "refused.json", "versions/"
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
    """A word that may not move up again in one place. ``percent`` None: it is out; else it stays in the
    trial it was rolled back to."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    country: str | None
    day: str
    why: str
    percent: int | None = None


class Refused(BaseModel):
    """The owner's no. ``country`` None: in every country."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    country: str | None
    day: str
    why: str


class Blocks:
    """The held and the refused words. Each stops every spelling with the same letters."""

    def __init__(self, held: Iterable[Held], refused: Iterable[Refused]) -> None:
        self.out = {(bare(h.word), h.country) for h in held if h.percent is None}
        self.kept = {(bare(h.word), h.country) for h in held}
        self.refused = {(bare(r.word), r.country) for r in refused}

    def stops(self, word: str, country: str | None) -> bool:
        """May this word not be released here?"""
        place = (bare(word), country)
        return place in self.out or place in self.refused or (bare(word), None) in self.refused

    def stays_as_it_is(self, word: str, country: str | None) -> bool:
        """May this live word not move up here?"""
        return (bare(word), country) in self.kept or self.stops(word, country)

    def removes(self, name: LearnedName) -> bool:
        """May this name not be live? A name for every country ends with a no in any one of them."""
        return self.stops(name.word, name.country) or \
            (name.stage == "everywhere" and self.anywhere(name.word))

    def anywhere(self, word: str) -> bool:
        """Is it held or refused in any place? Then it may not be released for every country."""
        return any(blocked == bare(word) for blocked, _ in self.kept | self.refused)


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

    def refused(self) -> list[Refused]:
        raw = self.blobs.get(REFUSED)
        return [Refused.model_validate(item) for item in json.loads(raw)] if raw else []

    def blocks(self) -> Blocks:
        return Blocks(self.held(), self.refused())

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
    def roll_back(self, to: int, *, by: str, day: str, why: str) -> int:
        """Make version ``to`` live again. What this takes away or makes smaller is held first, so the
        next run does not undo it; what it brings back or makes wider is held no longer. A no is stronger
        than a roll back: when ``to`` holds a word that may not be live now, a new version without that
        word goes live instead. Returns the live version."""
        live, target = self.live(), self.version(to)
        if live.version == target.version:
            return to
        smaller, wider = _differences(live, target, day, why)
        self._change(HELD, Held, add=smaller, remove=wider)
        blocks = self.blocks()
        if any(blocks.removes(name) for name in target.names):
            allowed = tuple(name for name in target.names if not blocks.removes(name))
            note = f"{why} (version {to} without the held or refused words)"
            return self._release_by(by, live, allowed, day, note)
        self._move(Move(to=to, was=live.version, by=by, day=day, why=why))
        return to

    def take_back(self, word: str, country: str | None, *, by: str, day: str, why: str) -> int:
        """Take one word out in one place, in every spelling with the same letters. A name for every
        country goes too: it would still answer there. Returns the live version, without the word."""
        same = [name for name in self.live().names if bare(name.word) == bare(word)]
        gone = [name for name in same if name.country == country]
        if not gone and not (country and any(name.stage == "everywhere" for name in same)):
            raise ValueError(f"'{word}' is not a learned name in {country or 'every country'}")
        holds = [_out(name, day, why) for name in gone] or \
            [Held(word=word_key(word), country=country, day=day, why=why)]
        self._change(HELD, Held, add=holds, remove=set())
        return self._without_blocked(by, day, why)

    def refuse(self, word: str, country: str | None, *, day: str, why: str) -> None:
        """The owner's no, kept for good: the word is not drafted, tested or released again, in any
        spelling. If it is live, it is taken back. ``country`` None: in every country."""
        self._change(REFUSED, Refused, add=[Refused(word=word_key(word), country=country, day=day, why=why)],
                     remove=set())
        self._without_blocked("owner", day, why)

    def allow(self, word: str, country: str | None) -> None:
        """Take back a no or a hold: the loop may look at the word again."""
        def same(item: Held | Refused) -> bool:
            return bare(item.word) == bare(word) and (country is None or item.country == country)
        if not any(map(same, [*self.held(), *self.refused()])):
            raise ValueError(f"'{word}' is neither held nor refused in {country or 'any country'}")
        for file, kind, items in ((HELD, Held, self.held()), (REFUSED, Refused, self.refused())):
            self._change(file, kind, add=[], remove={(i.word, i.country) for i in items if same(i)})

    def hold(self, names: Iterable[LearnedName], *, day: str, why: str) -> None:
        self._change(HELD, Held, add=[_out(name, day, why) for name in names], remove=set())

    def _without_blocked(self, by: str, day: str, why: str) -> int:
        """The live names without those that a hold or a no ends. Returns the live version."""
        live, blocks = self.live(), self.blocks()
        rest = tuple(name for name in live.names if not blocks.removes(name))
        return live.version if rest == live.names else self._release_by(by, live, rest, day, why)

    def _release_by(self, by: str, live: NamesVersion, names: tuple[LearnedName, ...], day: str,
                    why: str) -> int:
        """A person's own version, live when this returns. Each call is a run of its own."""
        number = self.release(NamesVersion(version=0, run=f"{by}-{uuid.uuid4().hex[:12]}", day=day,
                                           based_on=live.version, why=why, names=names))
        if self.pointer().version != number:
            raise Superseded(f"version {number} was released, but another one is live")
        return number

    def _change(self, file: str, kind: type[Held] | type[Refused], *, add: Iterable[Held | Refused],
                remove: set[tuple[str, str | None]]) -> None:
        """Rewrite one of the two lists. The newest entry for a word in a place wins."""
        added = {(item.word, item.country): item for item in add}
        if not added and not remove:
            return
        for _ in range(TRIES):
            raw = self.blobs.get(file)
            now = {(item.word, item.country): item
                   for item in map(kind.model_validate, json.loads(raw) if raw else [])}
            wanted = {place: item for place, item in {**now, **added}.items() if place not in remove}
            if wanted == now:
                return
            items = sorted(wanted.values(), key=lambda item: (item.word, item.country or ""))
            if self.blobs.replace(file, _bytes([i.model_dump(mode="json") for i in items]), JSON, raw):
                return
        raise Superseded(f"{file} keeps changing")


def _out(name: LearnedName, day: str, why: str) -> Held:
    return Held(word=name.word, country=name.country, day=day, why=why)


def _breadth(name: LearnedName) -> tuple[int, int]:
    return ("trial", "country", "everywhere").index(name.stage), name.percent


def _differences(live: NamesVersion, target: NamesVersion, day: str,
                 why: str) -> tuple[list[Held], set[tuple[str, str | None]]]:
    """(what going to ``target`` takes away or makes smaller, as holds; the places it opens again)."""
    now, then = {name.place: name for name in live.names}, {name.place: name for name in target.names}
    smaller, wider = [], set()
    for place, name in now.items():
        kept = then.get(place)
        if kept is None or kept.target != name.target:
            smaller.append(_out(name, day, why))
        elif _breadth(kept) < _breadth(name):
            smaller.append(_out(name, day, why).model_copy(update={"percent": kept.percent}))
    for place, name in then.items():
        before = now.get(place)
        if before is None or (before.target == name.target and _breadth(before) < _breadth(name)):
            wider.add(place)
    return smaller, wider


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
