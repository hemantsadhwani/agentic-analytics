"""What the loop collects, and nothing more: a word, its meaning if the person gave one, the country,
the day, and a scrambled code for the person.

    {"event": "unknown", "word": "sell out", "typed": "sell-out", "meaning": null,
     "country": "France", "day": "2026-12-28", "person": "9f2c..."}

**Never here:** the question, a name, an e-mail address, a user id, a conversation id.

**The scrambled code** is HMAC-SHA256 of the user id with a secret key (``LEARNING_PERSON_KEY``). A
plain hash could be undone by hashing every user id and comparing. With a key that the table does not
hold, somebody who reads the whole table cannot do that. The code is only used to count different
people. No key: nothing is collected.

**Anonymous visitors** all share one code, ``anonymous``. So one visitor with a thousand browsers
still counts as one person, and all of them together count as one too. That loses some honest
counting, on purpose: nobody can vote twice without signing in twice.

**One record for each person, word, country and event.** Its key is made of exactly these, so a
second click writes over the first. A person who changes their mind has one opinion: the last one.

Records expire after ``KEEP_DAYS``. The job reads them and never deletes them, so a run that dies
loses nothing.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import takewhile
from typing import Any, Literal

from agentic_reporting.learning.words import word_key
from agentic_reporting.store.base import MAX_LIMIT, ORG, PutOptions, StateStore

KIND = "learning_signal"
KEEP_DAYS = 90
ANONYMOUS = "anonymous"
CODE_LENGTH = 24
ANY_COUNTRY = "*"                  # in a record's key: the question named no country

Event = Literal["unknown", "meant", "used", "corrected"]


def person_code(user_id: str, secret: str) -> str:
    """The same person always gives the same code; the code never gives the person."""
    message = f"learning-person:{user_id}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()[:CODE_LENGTH]


@dataclass(frozen=True)
class Signal:
    """One thing one person did with one word."""

    event: Event
    typed: str                     # the word as typed, already screened (words.reason_not_to_save)
    person: str                    # person_code(...), or ANONYMOUS
    day: str
    meaning: str | None = None     # a target's id ("metric:reseller_sales"): targets.py
    country: str | None = None

    @property
    def word(self) -> str:
        return word_key(self.typed)

    @property
    def key(self) -> str:
        """The person first, so everything about one person can be found and deleted."""
        what = "|".join([self.event, self.word, self.country or ANY_COUNTRY])
        return f"{self.person}.{hashlib.sha256(what.encode()).hexdigest()[:32]}"


class Signals:
    """The records in the state store, under the owner everybody shares."""

    def __init__(self, store: StateStore) -> None:
        self.store = store

    def save(self, signal: Signal, now: float) -> None:
        expiry = PutOptions(expires_at=int(now) + KEEP_DAYS * 86400)
        self.store.put(ORG, KIND, signal.key, {**asdict(signal), "word": signal.word}, expiry)

    def read_all(self) -> list[Signal]:
        """Every live record, however many there are."""
        return [_signal(body) for _, body in self._items(after=None)]

    def forget(self, person: str) -> int:
        """Delete everything about one person; how many records that was."""
        theirs = takewhile(lambda key: key.startswith(f"{person}."),
                           (key for key, _ in self._items(after=f"{person}.")))
        return sum(self.store.delete(ORG, KIND, key) for key in list(theirs))

    def _items(self, after: str | None) -> Iterator[tuple[str, dict[str, Any]]]:
        while page := self.store.query(ORG, KIND, newest_first=False, limit=MAX_LIMIT, after=after):
            yield from page
            after = page[-1][0]


def _signal(body: dict[str, Any]) -> Signal:
    return Signal(**{name: body.get(name) for name in Signal.__dataclass_fields__})


def day_of(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
