"""The learned names: one word, what it means, where it holds, and who sees it. Plain data.

    trial        a share of the signed-in people who ask about that country
    country      everybody who asks about that country
    everywhere   every question

A word that people used without naming a country is a trial with no country: it is read only in
questions that name none, and it never leaves the trial by itself.

One version of the names is one file that never changes (``library.py`` keeps them).
"""

from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.learning.signals import ANONYMOUS

Stage = Literal["trial", "country", "everywhere"]


class LearnedName(BaseModel):
    """One learned name. ``country`` None: questions that name no country and, only at the stage
    "everywhere", every country without its own meaning for the word."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str                      # words.word_key
    typed: str                     # a spelling people use, to show
    target: str                    # targets.py: "metric:reseller_sales"
    country: str | None
    stage: Stage
    percent: int = Field(default=100, ge=1, le=100)      # of the signed-in people, in a trial
    people: int = Field(ge=0)      # different people who used it this way when it was decided
    since: str                     # the day it was first released
    item: str = ""                 # the main spelling of its item: spellings share their people

    @property
    def place(self) -> tuple[str, str | None]:
        """A word has one meaning in one place."""
        return self.word, self.country

    def seen_by(self, person: str | None) -> bool:
        """Does this person get the word? In a trial the same people always do."""
        if self.stage != "trial":
            return True
        if person is None or person == ANONYMOUS:
            return False
        draw = hashlib.sha256(f"{person}|{self.word}|{self.country}".encode()).hexdigest()
        return int(draw[:8], 16) % 100 < self.percent


class NamesVersion(BaseModel):
    """One immutable version. Version 0 is the product before it learned anything."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: int = Field(ge=0)
    run: str                       # the run, or the person, that made it
    day: str
    based_on: int = Field(ge=0)
    why: str
    names: tuple[LearnedName, ...] = ()

    def at(self, word: str, country: str | None) -> LearnedName | None:
        return next((name for name in self.names if name.place == (word, country)), None)


NOTHING_LEARNED = NamesVersion(version=0, run="none", day="", based_on=0, why="nothing learned yet")
