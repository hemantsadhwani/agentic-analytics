"""A person's yes: for one spelling, in one place, with one meaning. Plain data and rules; no store.

    yes to "fixies", Australia, Road Bikes
        covers      "fixies", "Fixies" and "fixie" in Australia, as Road Bikes, in every stage of its trial
        not         another spelling ("fix-ies"), another country, another meaning, or every country at once

The one rule: a name may be live only when a yes covers it (``library.py`` asks before every move of the
pointer). So nothing needs a rule of its own: a new spelling, a new meaning and "every country" are each
another name, and each waits for a yes of its own.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentic_reporting.learning.grouping import slug
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.words import bare

Place = tuple[str, str | None, bool]          # (word, country, for every country?)


def place_of(name: LearnedName) -> Place:
    """"Questions that name no country" and "every country" both have no country, and are two places."""
    return name.word, name.country, name.stage == "everywhere"


class _Asked(BaseModel):
    """What a person is asked about: exactly this, and nothing near it."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str                      # words.word_key: capitals and the plural make no other word
    typed: str                     # the spelling the person sees; the name goes live as it is typed here
    country: str | None
    target: str
    everywhere: bool = False

    @property
    def place(self) -> Place:
        return self.word, self.country, self.everywhere


class Yes(_Asked):
    """Who said yes, when and why. Only a person's command writes one."""

    by: str
    day: str
    why: str = Field(min_length=1)

    @field_validator("by")
    @classmethod
    def _somebody(cls, by: str) -> str:
        if sum(map(str.isalpha, by)) < 2:
            raise ValueError("a yes needs the name of the person who says it")
        return by.strip()

    def covers(self, name: LearnedName) -> bool:
        return (self.place, self.typed, self.target) == (place_of(name), name.typed, name.target)


class Waiting(_Asked):
    """A word that waits for a person. ``paper``: what the person sees (``asking.py``)."""

    id: str                        # entry_id: what the person types to answer
    since: str
    paper: dict[str, Any]


class Yeses:
    """All recorded yeses."""

    def __init__(self, found: Iterable[Yes]) -> None:
        self.found = list(found)

    def covers(self, name: LearnedName) -> bool:
        return any(yes.covers(name) for yes in self.found)

    def as_approved(self, name: LearnedName) -> LearnedName:
        """The name in the spelling the person said yes to: next month most people may type it another way,
        and "sell in" is found in other questions than "sell-in"."""
        said = next((yes for yes in self.found
                     if (yes.place, yes.target) == (place_of(name), name.target)), None)
        return name.model_copy(update={"typed": said.typed}) if said else name


def ended_by_no(asked: Iterable[_Asked], word: str, country: str | None) -> set[Place]:
    """The places a no to this word ends: every spelling with the same letters, there and for every
    country. ``country`` None: a no in every country."""
    return {one.place for one in asked if bare(one.word) == bare(word)
            and (country is None or one.everywhere or one.country == country)}


def without_country(asked: Iterable[_Asked], word: str) -> set[Place]:
    """The places a no ends that leaves the countries alone: questions that name no country, and the word
    for every country."""
    return {one.place for one in asked if bare(one.word) == bare(word) and one.country is None}


def entry_id(name: LearnedName) -> str:
    """"fixies.australia.3f2a9c". The last part changes with the spelling, the place and the meaning, so an
    answer can only reach what the person has seen."""
    seen = "|".join(map(str, (*place_of(name), name.typed, name.target)))
    return f"{slug(name.word, name.country)}.{hashlib.sha256(seen.encode()).hexdigest()[:6]}"
