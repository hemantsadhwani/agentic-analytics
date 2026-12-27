"""Words with the same meaning become one item, with the count of DIFFERENT people. No model but the
embedder, which only says how near two words are.

    sell-out (5 people), sellout (2 people), both meant reseller sales, France  →  one item, 7 people

Always inside one country: the same word in France and in Brazil is two items. Two words are joined
when they are near for the embedder (``settings.same_meaning``) AND the people who used them did not
mean different things. The embedder alone would join "sell-in" and "sell-out".

An item holds counts, never the codes of the people: everything after this step works on numbers.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentic_reporting.embeddings import cosine
from agentic_reporting.learning.policy import Settings
from agentic_reporting.learning.signals import Signal

Place = tuple[str, str | None]             # (word, country)


@dataclass
class WordUse:
    """What different people did with one word in one country. Sets of scrambled codes."""

    word: str
    country: str | None
    typed: Counter[str] = field(default_factory=Counter)
    asked: set[str] = field(default_factory=set)
    meant: dict[str, str] = field(default_factory=dict)          # person → target
    used: dict[str, str] = field(default_factory=dict)           # person → the last day they used it
    corrected: dict[str, str | None] = field(default_factory=dict)      # person → what they meant

    @property
    def spelling(self) -> str:
        """The way most people type it."""
        return min(self.typed, key=lambda text: (-self.typed[text], text))


def uses_of(signals: Iterable[Signal]) -> dict[Place, WordUse]:
    """The signals, word by word and country by country."""
    uses: dict[Place, WordUse] = {}
    for signal in sorted(signals, key=lambda s: (s.day, s.key)):
        use = uses.setdefault((signal.word, signal.country), WordUse(signal.word, signal.country))
        use.typed[signal.typed] += 1
        if signal.event == "used":
            use.used[signal.person] = signal.day
        elif signal.event == "corrected":
            use.corrected[signal.person] = signal.meaning
        else:
            use.asked.add(signal.person)
            if signal.event == "meant" and signal.meaning:
                use.meant[signal.person] = signal.meaning
    return uses


class Spelling(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    word: str
    typed: str
    people: int


class Item(BaseModel):
    """One thing people say in one country, ready to be judged."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    country: str | None
    spellings: tuple[Spelling, ...]
    people: int                                 # different people who used any of the spellings
    meanings: dict[str, int]                    # target → different people who meant it

    @property
    def target(self) -> str | None:
        """What most people meant, or None when nobody said, or two meanings are level."""
        ranked = sorted(self.meanings.values(), reverse=True)
        if not ranked or (len(ranked) > 1 and ranked[0] == ranked[1]):
            return None
        return max(self.meanings, key=lambda target: self.meanings[target])

    @property
    def agreeing(self) -> int:
        return self.meanings.get(self.target or "", 0)

    @property
    def agreement(self) -> float:
        told = sum(self.meanings.values())
        return self.agreeing / told if told else 0.0


def _meanings(uses: list[WordUse]) -> dict[str, int]:
    """Target → different people. Somebody who meant two things with these words counts for none."""
    said: dict[str, set[str]] = {}
    for use in uses:
        for person, target in use.meant.items():
            said.setdefault(person, set()).add(target)
    counts = Counter(next(iter(targets)) for targets in said.values() if len(targets) == 1)
    return dict(sorted(counts.items()))


def _top(use: WordUse) -> str | None:
    counts = Counter(use.meant.values()).most_common(1)
    return counts[0][0] if counts else None


def _joins(use: WordUse, group: list[WordUse], vectors: dict[str, list[float]], settings: Settings) -> bool:
    """Near the group's first word, and nobody meant something else by it."""
    tops = {top for top in (_top(use), *(_top(other) for other in group)) if top is not None}
    near = cosine(vectors[use.spelling], vectors[group[0].spelling]) >= settings.same_meaning
    return len(tops) <= 1 and near


def group(uses: list[WordUse], embedder: Any, settings: Settings) -> tuple[list[Item], float]:
    """The items, the most used first, and what the embedder cost."""
    if not uses:
        return [], 0.0
    spellings = sorted({use.spelling for use in uses})
    vectors, cost = embedder.embed_with_cost(spellings, kind="document")
    by_spelling = dict(zip(spellings, vectors, strict=True))
    groups: list[list[WordUse]] = []
    for use in sorted(uses, key=lambda u: (-len(u.asked), u.word, u.country or "")):
        home = next((g for g in groups if g[0].country == use.country
                     and _joins(use, g, by_spelling, settings)), None)
        if home is None:
            groups.append([use])
        else:
            home.append(use)
    return [_item(members) for members in groups], cost


def _item(members: list[WordUse]) -> Item:
    first = members[0]
    people = set().union(*(use.asked for use in members))
    spellings = tuple(Spelling(word=use.word, typed=use.spelling, people=len(use.asked)) for use in members)
    return Item(id=slug(first.word, first.country), country=first.country, spellings=spellings,
                people=len(people), meanings=_meanings(members))


def slug(word: str, country: str | None) -> str:
    """A safe file name for a word in a place: "sell-out.france". Letters outside a to z are coded."""
    def safe(text: str) -> str:
        plain = "".join(ch if ch.isascii() and ch.isalnum() else "-" if ch == " " else f"_{ord(ch):x}_"
                        for ch in text.lower())
        return plain[:60]
    return f"{safe(word)}.{safe(country) if country else 'no-country'}"
