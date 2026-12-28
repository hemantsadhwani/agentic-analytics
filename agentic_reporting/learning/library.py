"""Where the versions of the learned names live, and which one is live.

    versions/000004.json    one version, written once and never changed
    live.json               the pointer: {"version": 4, "moves": [...]}. Going back is this one number.
    held.json               words that were taken back, or rolled back to a smaller stage: the loop
                            never releases or widens them again by itself
    refused.json            words the owner said no to, in every spelling, for good
    waiting.json            words that wait for a person, each with the paper that person reads
    yeses.json              who said yes to which word, where, with which meaning. The job never writes it

**Nothing is live without a person's yes** (``approvals.py``). Every way to another version ends in
``_move``, and ``_move`` refuses a version that holds a name without one. A no ends the yes first and then
looks at the live version; a move looks at the yeses once more after it has moved. So when both happen at
the same moment, one of them sees the other, and the word goes.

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
from collections.abc import Callable, Collection, Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning.approvals import Waiting, Yes, Yeses, ended_by_no, place_of, without_country
from agentic_reporting.learning.blocks import Blocks, Held, Refused
from agentic_reporting.learning.names import NOTHING_LEARNED, LearnedName, NamesVersion
from agentic_reporting.learning.words import bare, word_key

log = logging.getLogger(__name__)
LIVE, HELD, REFUSED, VERSIONS = "live.json", "held.json", "refused.json", "versions/"
WAITING, YESES = "waiting.json", "yeses.json"
JSON = "application/json"
MAX_MOVES = 500                    # of the pointer's history, the newest are kept
TRIES = 5


class Superseded(RuntimeError):
    """Somebody else released or rolled back meanwhile. Not retried: the next run starts afresh."""


class NotApproved(RuntimeError):
    """A version holds a word that no person has said yes to. It never goes live."""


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


Entry = Held | Refused | Waiting | Yes


def _bytes(value: Any) -> bytes:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _file_of(version: int) -> str:
    return f"{VERSIONS}{version:06d}.json"


class Library:
    """``for_a_person``: only the command line of a person may record a yes (``__main__.py``). The job and
    the app have a library without it, and on AWS the job has no right to write the file either."""

    def __init__(self, blobs: BlobStore, for_a_person: bool = False) -> None:
        self.blobs, self.for_a_person = blobs, for_a_person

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

    def _list(self, file: str, kind: type[Any]) -> list[Any]:
        raw = self.blobs.get(file)
        return [kind.model_validate(item) for item in json.loads(raw)] if raw else []

    def held(self) -> list[Held]:
        return self._list(HELD, Held)

    def refused(self) -> list[Refused]:
        return self._list(REFUSED, Refused)

    def waiting(self) -> list[Waiting]:
        """The words that wait for a person's answer."""
        return self._list(WAITING, Waiting)

    def yeses(self) -> Yeses:
        return Yeses(self._list(YESES, Yes))

    def blocks(self) -> Blocks:
        return Blocks(self.held(), self.refused())

    def allowed(self, names: Iterable[LearnedName]) -> tuple[LearnedName, ...]:
        """Those of the names that may be live now: a yes covers each, and no hold and no refusal ends it."""
        blocks, yeses = self.blocks(), self.yeses()
        return tuple(name for name in names if yeses.covers(name) and not blocks.removes(name))

    # --- a person's answer -----------------------------------------------------------------------
    def ask(self, words: Iterable[Waiting]) -> None:
        """Put words before a person. One that was answered meanwhile is not asked about again."""
        blocks, answered = self.blocks(), {(yes.place, yes.target) for yes in self.yeses().found}
        new = [word for word in words if (word.place, word.target) not in answered
               and not blocks.stops(word.word, word.country)
               and not (word.everywhere and blocks.anywhere(word.word))]
        self._change(WAITING, Waiting, add=new)

    def find_waiting(self, entry: str) -> Waiting:
        found = next((word for word in self.waiting() if word.id == entry), None)
        if found is None:
            raise ValueError(f"no word waits under the id '{entry}'")
        return found

    def say_yes(self, entry: str, *, by: str, day: str, why: str) -> Yes:
        """A named person's yes to exactly the word that waits under this id. It makes nothing live: the
        next run tests the word again and starts its trial."""
        if not self.for_a_person:
            raise PermissionError("only a person's command may say yes")
        asked = self.find_waiting(entry)
        if any((n.word, n.country) == (asked.word, asked.country) and n.target != asked.target
               for n in self.live().names):
            raise ValueError("this word is live there with another meaning: take that one back first")
        yes = Yes(word=asked.word, typed=asked.typed, country=asked.country, target=asked.target,
                  everywhere=asked.everywhere, by=by, day=day, why=why)
        self._change(YESES, Yes, add=[yes])
        self._change(WAITING, Waiting, remove={asked.place})
        return yes

    def say_no(self, entry: str, *, by: str, day: str, why: str) -> None:
        """A named person's no to the word under this id, in every spelling with the same letters. A no to
        a word without a country leaves the countries that have the word alone."""
        asked, note = self.find_waiting(entry), f"{why} (no by {by})"
        if asked.country is not None:
            self.refuse(asked.word, asked.country, day=day, why=note)
            return
        trials = [name for name in self.live().names if bare(name.word) == bare(asked.word)
                  and name.country is None and asked.everywhere]
        if trials:                 # only "every country" was refused: these trials stay as small as they are
            self._change(HELD, Held, add=[_out(name, day, note, name.percent) for name in trials])
            self._change(WAITING, Waiting, remove={asked.place})
            return
        self._change(HELD, Held, add=[Held(word=asked.word, country=None, day=day, why=note)])
        self._end_yeses(lambda entries: without_country(entries, asked.word))
        self._without_blocked(by, day, note)

    def _end_yeses(self, ended: Callable[[Iterable[Any]], set[Any]]) -> None:
        """A no ends the yeses it speaks about, and nobody is asked about these words any more."""
        self._change(YESES, Yes, remove=ended(self.yeses().found))
        self._change(WAITING, Waiting, remove=ended(self.waiting()))

    # --- releasing -------------------------------------------------------------------------------
    def release(self, new: NamesVersion) -> int:
        """Store ``new`` under the next free number and make it live. Safe to repeat: the same
        ``run`` releases once. ``new.version`` is ignored; ``new.based_on`` must still be live. A name
        without a yes stops the release before anything is stored."""
        pointer, _ = self._pointer()
        done = next((move for move in pointer.moves if move.by == new.run), None)
        if done is not None:
            return done.to
        if pointer.version != new.based_on:
            raise Superseded(f"version {pointer.version} is live, this run began at {new.based_on}")
        self._check_yeses(new.names)
        number = self._stored_by(new) or self._store(new)
        self._move(Move(to=number, was=new.based_on, by=new.run, day=new.day, why=new.why))
        return number

    def _stored_by(self, new: NamesVersion) -> int | None:
        """The version a dead attempt of the same run left behind, if any. After a no in between, the
        names are others, and the old file stays unused."""
        kept = ((number, self.version(number)) for number in reversed(self.numbers()) if number)
        return next((number for number, old in kept if (old.run, old.names) == (new.run, new.names)), None)

    def _store(self, new: NamesVersion) -> int:
        for _ in range(TRIES):
            number = self.numbers()[-1] + 1
            body = new.model_copy(update={"version": number}).model_dump(mode="json")
            if self.blobs.put_new(_file_of(number), _bytes(body), JSON):
                return number
        raise Superseded("other runs keep taking the next version number")

    def _check_yeses(self, names: Iterable[LearnedName]) -> None:
        yeses, names = self.yeses(), list(names)
        missing = sum(not yeses.covers(name) for name in names)
        if missing:                # no word in the message: it goes to a log
            raise NotApproved(f"{missing} of {len(names)} names have no person's yes: nothing was released")

    def _move(self, move: Move) -> None:
        """The one place where the pointer changes, so the one place that asks for the yeses."""
        self._check_yeses(self.version(move.to).names)
        pointer, raw = self._pointer()
        if pointer.version != move.was:
            raise Superseded(f"version {pointer.version} is live, not {move.was}")
        moved = Pointer(version=move.to, moves=(*pointer.moves, move)[-MAX_MOVES:])
        if not self.blobs.replace(LIVE, _bytes(moved.model_dump(mode="json")), JSON, raw):
            raise Superseded("the pointer moved while this version was being released")
        self._without_blocked(move.by, move.day, "a no came during the release")

    # --- going back ------------------------------------------------------------------------------
    def roll_back(self, to: int, *, by: str, day: str, why: str) -> int:
        """Make version ``to`` live again. What this takes away or makes smaller is held first, so the
        next run does not undo it; what it brings back or makes wider is held no longer. A no is stronger
        than a roll back: when ``to`` holds a word that may not be live now, or whose yes has ended, a new
        version without that word goes live instead. Returns the live version."""
        live, target, yeses = self.live(), self.version(to), self.yeses()
        if live.version == target.version:
            return to
        approved = tuple(name for name in target.names if yeses.covers(name))
        smaller, wider = _differences(live, target.model_copy(update={"names": approved}), day, why)
        self._change(HELD, Held, add=smaller, remove=wider)
        allowed = self.allowed(approved)
        if allowed != target.names:
            note = f"{why} (version {to} without the held or refused words, or those without a yes)"
            return self._release_by(by, live, allowed, day, note)
        self._move(Move(to=to, was=live.version, by=by, day=day, why=why))
        return to

    def take_back(self, word: str, country: str | None, *, by: str, day: str, why: str) -> int:
        """Take one word out in one place, in every spelling with the same letters. A name for every
        country goes too: it would still answer there. The yeses end with it: to come back, the word needs
        a new one. Returns the live version, without the word."""
        same = [name for name in self.live().names if bare(name.word) == bare(word)]
        gone = [name for name in same if name.country == country]
        if not gone and not (country and any(name.stage == "everywhere" for name in same)):
            raise ValueError(f"'{word}' is not a learned name in {country or 'every country'}")
        holds = [_out(name, day, why) for name in gone] or \
            [Held(word=word_key(word), country=country, day=day, why=why)]
        self._change(HELD, Held, add=holds)
        self._end_yeses(lambda entries: ended_by_no(entries, word, country) if country
                        else without_country(entries, word))
        return self._without_blocked(by, day, why)

    def refuse(self, word: str, country: str | None, *, day: str, why: str) -> None:
        """The owner's no, kept for good: the word is not drafted, tested or released again, in any
        spelling. If it is live, it is taken back. ``country`` None: in every country."""
        self._change(REFUSED, Refused, add=[Refused(word=word_key(word), country=country, day=day, why=why)])
        self._end_yeses(lambda entries: ended_by_no(entries, word, country))
        self._without_blocked("owner", day, why)

    def allow(self, word: str, country: str | None) -> None:
        """Take back a no or a hold: the loop may look at the word again. A yes from before is not used
        again, except for a name that is live under it: a person is asked anew."""
        def same(item: Held | Refused) -> bool:
            return bare(item.word) == bare(word) and (country is None or item.country == country)
        if not any(map(same, [*self.held(), *self.refused()])):
            raise ValueError(f"'{word}' is neither held nor refused in {country or 'any country'}")
        live = set(map(place_of, self.live().names))
        self._change(YESES, Yes, remove=ended_by_no(self.yeses().found, word, country) - live)
        for file, kind, items in ((HELD, Held, self.held()), (REFUSED, Refused, self.refused())):
            self._change(file, kind, remove={item.place for item in items if same(item)})

    def hold(self, names: Iterable[LearnedName], *, day: str, why: str) -> None:
        self._change(HELD, Held, add=[_out(name, day, why) for name in names])

    def _without_blocked(self, by: str, day: str, why: str) -> int:
        """The live names without those that a hold or a no ends. Returns the live version."""
        live = self.live()
        rest = self.allowed(live.names)
        return live.version if rest == live.names else self._release_by(by, live, rest, day, why)

    def _release_by(self, by: str, live: NamesVersion, names: tuple[LearnedName, ...], day: str,
                    why: str) -> int:
        """A person's own version, live when this returns. Each call is a run of its own."""
        number = self.release(NamesVersion(version=0, run=f"{by}-{uuid.uuid4().hex[:12]}", day=day,
                                           based_on=live.version, why=why, names=names))
        if self.pointer().version != number:
            raise Superseded(f"version {number} was released, but another one is live")
        return number

    def _change(self, file: str, kind: type[Any], *, add: Iterable[Entry] = (),
                remove: Collection[Any] = ()) -> None:
        """Rewrite one of the lists. The newest entry for a place wins."""
        added = {item.place: item for item in add}
        if not added and not remove:
            return
        for _ in range(TRIES):
            raw = self.blobs.get(file)
            now = {item.place: item
                   for item in map(kind.model_validate, json.loads(raw) if raw else [])}
            wanted = {place: item for place, item in {**now, **added}.items() if place not in remove}
            if wanted == now:
                return
            items = sorted(wanted.values(), key=lambda item: (item.word, item.country or ""))
            if self.blobs.replace(file, _bytes([i.model_dump(mode="json") for i in items]), JSON, raw):
                return
        raise Superseded(f"{file} keeps changing")


def _out(name: LearnedName, day: str, why: str, percent: int | None = None) -> Held:
    return Held(word=name.word, country=name.country, day=day, why=why, percent=percent)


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
            smaller.append(_out(name, day, why, kept.percent))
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
