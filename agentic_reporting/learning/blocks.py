"""The noes: what was taken back, rolled back or refused, and which names that stops. Plain data and rules."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict

from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.words import bare


class Held(BaseModel):
    """A word that may not move up again in one place. ``percent`` None: it is out; else it stays in the
    trial it was rolled back to."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    country: str | None
    day: str
    why: str
    percent: int | None = None

    @property
    def place(self) -> tuple[str, str | None]:
        return self.word, self.country


class Refused(BaseModel):
    """The owner's no. ``country`` None: in every country."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    country: str | None
    day: str
    why: str

    @property
    def place(self) -> tuple[str, str | None]:
        return self.word, self.country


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
