"""Who sees a learned name next: wider, narrower or gone. Code only.

    new → trial (a few people) → country (everybody asking about it) → everywhere
                 |                     |
                 └── taken back when too many of its users correct it ──┘

A name moves up only when enough DIFFERENT people use it in the same way. It never moves up because
time has passed: a trial that nobody uses stays a trial.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from agentic_reporting.learning.grouping import Item, Place, WordUse
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import Settings


@dataclass(frozen=True)
class Move:
    """One name's change in this run: ``after`` None means it is taken back."""

    before: LearnedName | None
    after: LearnedName | None
    why: str


def _support(name: LearnedName, use: WordUse) -> tuple[set[str], set[str], set[str]]:
    """(people who used the released name and let it stand, people who object, everybody for it).
    One person has one voice: a correction counts more than their earlier use."""
    objects = {person for person, target in use.corrected.items() if target != name.target}
    objects |= {person for person, target in use.meant.items() if target != name.target}
    users = {person for person, day in use.used.items() if day >= name.since} - objects
    agrees = {person for person, target in use.meant.items() if target == name.target} - objects
    return users, objects, users | agrees


def move_of(name: LearnedName, use: WordUse, settings: Settings) -> Move | None:
    """What happens to one released name, or None when it stays as it is."""
    users, objects, people = _support(name, use)
    if objects and len(objects) / len(objects | people) > settings.max_corrected:
        return Move(name, None, f"{len(objects)} of {len(objects | people)} people mean something else")
    if name.stage != "trial":
        return None
    enough = len(users) >= settings.trial_people and len(people) >= settings.country_people
    if enough:
        stage = "country" if name.country else "everywhere"
        after = name.model_copy(update={"stage": stage, "percent": 100, "people": len(people)})
        return Move(name, after, f"{len(users)} people used it in the trial, {len(people)} use it this way")
    wider = next((step for step in settings.trial_steps if step > name.percent), None)
    if wider is None:
        return None
    return Move(name, name.model_copy(update={"percent": wider}), f"the trial widens to {wider}%")


def _shared_use(name: LearnedName, live: Iterable[LearnedName], uses: Mapping[Place, WordUse]) -> WordUse:
    """What people did with any spelling of the same word: "etail" and "e-tail" have one crowd."""
    shared = WordUse(*name.place)
    for other in live:
        if (other.item, other.country, other.target) != (name.item, name.country, name.target):
            continue
        use = uses.get(other.place) or WordUse(*other.place)
        shared.meant |= use.meant
        shared.corrected |= use.corrected
        for person, day in use.used.items():
            shared.used[person] = max(day, shared.used.get(person, day))
    return shared


def moves(live: Iterable[LearnedName], uses: Mapping[Place, WordUse], settings: Settings) -> list[Move]:
    names = list(live)
    found = [move_of(name, _shared_use(name, names, uses), settings) for name in names]
    return [move for move in found if move is not None]


def everywhere(live: Iterable[LearnedName], uses: Mapping[Place, WordUse], settings: Settings,
               day: str) -> list[Move]:
    """Words that several countries already use in the same way, and no country in another way."""
    by_word: dict[str, list[LearnedName]] = {}
    for name in live:
        by_word.setdefault(name.word, []).append(name)
    found = []
    for word, names in sorted(by_word.items()):
        settled = [name for name in names if name.stage == "country"]
        people = sum(name.people for name in settled)
        same = len({name.target for name in names}) == 1
        if (len(settled) < settings.everywhere_countries or people < settings.everywhere_people or not same
                or any(name.country is None for name in names) or _disputed(word, names[0].target, uses)):
            continue
        after = settled[0].model_copy(update={"country": None, "stage": "everywhere", "people": people,
                                              "since": day})
        found.append(Move(None, after, f"{len(settled)} countries and {people} people use it the same way"))
    return found


def _disputed(word: str, target: str, uses: Mapping[Place, WordUse]) -> bool:
    """Did anybody, anywhere, mean something else by it?"""
    return any(meaning != target for (used_word, _), use in uses.items() if used_word == word
               for meaning in [*use.meant.values(), *use.corrected.values()])


def first_trial(item: Item, target: str, settings: Settings, day: str) -> list[LearnedName]:
    """A new name for its first few people, in each spelling that enough people typed."""
    return [LearnedName(word=spelling.word, typed=spelling.typed, target=target, country=item.country,
                        stage="trial", percent=settings.trial_steps[0], people=item.agreeing, since=day,
                        item=item.spellings[0].word)
            for spelling in item.spellings]
