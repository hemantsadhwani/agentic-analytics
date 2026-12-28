"""What the loop collects, and nothing more: a word, what the person meant by it, the country, the day,
and a scrambled code for the person.

    {"event": "meant", "word": "umsatz", "typed": "Umsatz", "meaning": "metric:total_sales",
     "country": "Germany", "day": "2026-12-28", "person": "9f2c..."}

**Four events.** ``meant``: a signed-in person used one word the product did not know, and their next
question said what it means. ``took``: the same, but they only took the product's own suggestion.
``used``: they used a learned word. ``corrected``: they said that a learned word means another thing (an
empty meaning: a thing the product does not know). A word nobody explained is NOT stored: no decision
needs it.

**Never here:** the question, an e-mail address, a user id, a conversation id. **Still possible:** the
word itself is what a person typed. The screen (``words.py``) cannot know every name, so a word in
small letters that is somebody's name is stored when the same person then "explains" it.

**The scrambled code** is HMAC-SHA256 of the user id with a secret key (``LEARNING_PERSON_KEY``). A
plain hash could be undone by hashing every user id and comparing. With a key that the table does not
hold, somebody who reads the whole table cannot do that. The code is only used to count different
people. It counts ACCOUNTS: one person with four accounts looks like four people. No key: nothing is
collected.

**Anonymous visitors** leave nothing here. Nobody can say who they are, so they could not be counted.

**One record for each person, word, country and event.** Its key is made of exactly these, so a
second click writes over the first. A person who changes their mind has one opinion: the last one.

Records expire after ``KEEP_DAYS``, and "forget everything" deletes a person's own. The job reads them
and never deletes them, so a run that dies loses nothing.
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

Event = Literal["meant", "took", "used", "corrected"]


def person_code(user_id: str, secret: str) -> str:
    """The same person always gives the same code; the code never gives the person."""
    message = f"learning-person:{user_id}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()[:CODE_LENGTH]


@dataclass(frozen=True)
class Signal:
    """One thing one person did with one word."""

    event: Event
    typed: str                     # the word as typed, already screened (words.reason_not_to_save)
    person: str                    # person_code(...)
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
