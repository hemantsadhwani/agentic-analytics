"""How many DIFFERENT people mean the same thing by a word, and which spellings are one word. No model but
the embedder, which only says how near two words are.

    etail (5 people), e-tail (3 people), both explained as internet sales, Canada
        →  two items, "etail" and "e-tail", each with 8 people behind its meaning

**One item for each spelling.** Spellings of one word share their people, and nothing else: each is
drafted, judged, tested and released alone, so one can never pull another in or hold it back. A
spelling shares only when enough of its OWN people explained it, in the same way.

Always inside one country: the same word in France and in Brazil is two items. The embedder alone
would join "sell-in" and "sell-out", so nearness is never enough: their people must agree too.

An item holds counts, never the codes of the people: everything after this step works on numbers.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentic_reporting.embeddings import cosine
from agentic_reporting.learning.policy import Settings
from agentic_reporting.learning.signals import Signal

Place = tuple[str, str | None]             # (word, country)


@dataclass
class WordUse:
    """What different people did with one word in one country, by their scrambled codes."""

    word: str
    country: str | None
    typed: Counter[str] = field(default_factory=Counter)
    meant: dict[str, str] = field(default_factory=dict)          # person → target
    meant_on: dict[str, str] = field(default_factory=dict)       # person → the last day they explained it
    used: dict[str, str] = field(default_factory=dict)           # person → the last day they used it
    corrected: dict[str, str] = field(default_factory=dict)      # person → what they meant instead

    @property
    def spelling(self) -> str:
        """The way most people type it."""
        return min(self.typed, key=lambda text: (-self.typed[text], text))

    @property
    def top(self) -> tuple[str | None, int]:
        """(what most of its own people meant, how many of them)."""
        counts = Counter(self.meant.values()).most_common(1)
        return counts[0] if counts else (None, 0)


def uses_of(signals: Iterable[Signal]) -> dict[Place, WordUse]:
    """The signals, word by word and country by country."""
    uses: dict[Place, WordUse] = {}
    for signal in sorted(signals, key=lambda s: (s.day, s.key)):
        use = uses.setdefault((signal.word, signal.country), WordUse(signal.word, signal.country))
        use.typed[signal.typed] += 1
        if signal.event == "used":
            use.used[signal.person] = signal.day
        elif signal.meaning is None:
            continue
        elif signal.event == "corrected":
            use.corrected[signal.person] = signal.meaning
        elif signal.event == "meant":
            use.meant[signal.person] = signal.meaning
            use.meant_on[signal.person] = signal.day
    return uses


class Item(BaseModel):
    """One spelling in one country, ready to be judged."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    word: str
    typed: str
    country: str | None
    family: str                                 # the main spelling of the word it belongs to
    own_people: int                             # different people who explained this very spelling
    meanings: dict[str, int]                    # target → different people, all spellings of the word

    @property
    def people(self) -> int:
        """Different people who gave one meaning."""
        return sum(self.meanings.values())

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
        return self.agreeing / self.people if self.people else 0.0


def _meanings(uses: list[WordUse]) -> dict[str, int]:
    """Target → different people. Somebody who meant two things with these words counts for none."""
    said: dict[str, set[str]] = {}
    for use in uses:
        for person, target in use.meant.items():
            said.setdefault(person, set()).add(target)
    counts = Counter(next(iter(targets)) for targets in said.values() if len(targets) == 1)
    return dict(sorted(counts.items()))


def _may_share(use: WordUse, settings: Settings, plain: Callable[[str], bool]) -> bool:
    """Has this spelling enough people of its own who agree, and is it a plain word?"""
    _, agreeing = use.top
    enough = agreeing >= settings.min_people_a_spelling and agreeing / len(use.meant) >= settings.agreement
    return enough and plain(use.word)


def _one_word(use: WordUse, group: list[WordUse], vectors: dict[str, list[float]],
              settings: Settings) -> bool:
    """Same country, same meaning for its own people, and near the group's first spelling."""
    first = group[0]
    return (use.country == first.country and use.top[0] == first.top[0]
            and cosine(vectors[use.spelling], vectors[first.spelling]) >= settings.same_meaning)


def group(uses: list[WordUse], embedder: Any, settings: Settings,
          plain: Callable[[str], bool] = lambda word: True) -> tuple[list[Item], float]:
    """An item for each spelling, the best explained first, and what the embedder cost. ``plain``: False
    for a word that code already doubts; such a word shares nothing."""
    if not uses:
        return [], 0.0
    spellings = sorted({use.spelling for use in uses})
    vectors, cost = embedder.embed_with_cost(spellings, kind="document")
    by_spelling = dict(zip(spellings, vectors, strict=True))
    groups: list[list[WordUse]] = []                 # words that may still take a spelling in
    alone: list[list[WordUse]] = []
    for use in sorted(uses, key=lambda u: (-len(u.meant), u.word, u.country or "")):
        if not _may_share(use, settings, plain):
            alone.append([use])
            continue
        home = next((g for g in groups if _one_word(use, g, by_spelling, settings)), None)
        if home is None:
            groups.append([use])
        else:
            home.append(use)
    items = [_item(use, members) for members in [*groups, *alone] for use in members]
    return sorted(items, key=lambda item: (-item.agreeing, item.id)), cost


def _item(use: WordUse, family: list[WordUse]) -> Item:
    return Item(id=slug(use.word, use.country), word=use.word, typed=use.spelling, country=use.country,
                family=family[0].word, own_people=len(use.meant), meanings=_meanings(family))


def slug(word: str, country: str | None) -> str:
    """A safe file name for a word in a place: "sell-in.france". Letters outside a to z are coded."""
    def safe(text: str) -> str:
        plain = "".join(ch if ch.isascii() and ch.isalnum() else "-" if ch == " " else f"_{ord(ch):x}_"
                        for ch in text.lower())
        return plain[:60]
    return f"{safe(word)}.{safe(country) if country else 'no-country'}"
