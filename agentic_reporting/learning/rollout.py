"""Who sees a learned name next: wider, narrower or gone. Code only.

    new → trial (a few people) → country (everybody asking about it) → everywhere
                 |                     |
                 └── taken back when enough of its users say it means something else ──┘

A name moves up only when enough DIFFERENT people use it in the same way. It never moves up because
time has passed: even the second trial step needs people who typed the word again since the first.
What a person rolled back or held (``library.Blocks``) never moves up at all.

A word taught in questions that name no country stays a trial, for such questions only. It becomes a
word for every country in one way: enough countries use it, with enough different people in all.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from agentic_reporting.learning.grouping import Item, Place, WordUse
from agentic_reporting.learning.library import Blocks
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import Settings
from agentic_reporting.learning.words import bare


@dataclass(frozen=True)
class Move:
    """One name's change in this run: ``after`` None means it is taken back."""

    before: LearnedName | None
    after: LearnedName | None
    why: str
    meant_instead: dict[str, int] = field(default_factory=dict)      # target → people, for the owner


def _objects(name: LearnedName, use: WordUse) -> dict[str, str]:
    """People who mean something else by THIS spelling, and what. A correction counts more than an
    earlier use: one person has one voice."""
    return {person: target for person, target in (use.meant | use.corrected).items() if target != name.target}


def _supporters(name: LearnedName, use: WordUse) -> set[str]:
    """People who used the released name and let it stand, or explained it in the same way."""
    users = {person for person, day in use.used.items() if day >= name.since}
    agrees = {person for person, target in use.meant.items() if target == name.target}
    return (users | agrees) - set(_objects(name, use))


def _family(name: LearnedName, live: Iterable[LearnedName], uses: Mapping[Place, WordUse]) -> list[WordUse]:
    """The uses of every live spelling of the same word: "etail" and "e-tail" have one crowd."""
    return [uses.get(other.place) or WordUse(*other.place) for other in live
            if (other.item, other.country, other.target) == (name.item, name.country, name.target)]


def _too_many_object(objects: dict[str, str], people: int, settings: Settings) -> bool:
    return len(objects) >= settings.min_objectors and len(objects) / people > settings.max_corrected


def _taken_back(name: LearnedName, use: WordUse, settings: Settings) -> Move | None:
    """Only this spelling's own people can take it back, and never one person alone."""
    objects = _objects(name, use)
    people = len(set(objects) | _supporters(name, use))
    if not _too_many_object(objects, people, settings):
        return None
    return Move(name, None, f"taken back: {len(objects)} of {people} people mean something else",
                dict(Counter(objects.values())))


def _wider(name: LearnedName, use: WordUse, family: list[WordUse], settings: Settings) -> Move | None:
    """The next step of a trial."""
    if len(_supporters(name, use)) < settings.min_people_a_spelling:
        return None                                  # carried by the other spellings only
    people = {person for other in family for person in _supporters(name, other)}
    users = people & {person for other in family for person, day in other.used.items() if day >= name.since}
    if name.country and len(users) >= settings.trial_people and len(people) >= settings.country_people:
        after = name.model_copy(update={"stage": "country", "percent": 100, "people": len(people)})
        return Move(name, after, f"{len(users)} people used it in the trial, {len(people)} use it this way")
    again = {person for other in family for person, day in other.meant_on.items() if day > name.since}
    step = next((step for step in settings.trial_steps if step > name.percent), None)
    since = users | (again & people)                 # typed again, by people who mean this by it
    if step is None or len(since) < settings.trial_people:
        return None
    return Move(name, name.model_copy(update={"percent": step}),
                f"{len(since)} people used the word again in this way: the trial widens to {step}%")


def moves(live: Iterable[LearnedName], uses: Mapping[Place, WordUse], settings: Settings,
          blocks: Blocks) -> list[Move]:
    names, found = list(live), []
    for name in names:
        use = uses.get(name.place) or WordUse(*name.place)
        move = _taken_back(name, use, settings)
        if move is None and name.stage == "trial" and not blocks.stays_as_it_is(*name.place):
            move = _wider(name, use, _family(name, names, uses), settings)
        found.append(move)
    taken = [move for move in found if move is not None]
    return taken + _everywhere_too(names, taken)


def _everywhere_too(names: list[LearnedName], taken: list[Move]) -> list[Move]:
    """A word that one country's people took back does not hold for every country any more."""
    gone = {bare(move.before.word): move.before for move in taken
            if move.after is None and move.before is not None and move.before.country is not None}
    return [Move(name, None, f"taken back with {gone[bare(name.word)].country}: it held for every country")
            for name in names if name.stage == "everywhere" and bare(name.word) in gone
            and all(move.before != name for move in taken)]


def everywhere(live: Iterable[LearnedName], uses: Mapping[Place, WordUse], settings: Settings,
               blocks: Blocks, day: str) -> list[Move]:
    """Words that several countries already use in the same way, and no country in another way."""
    by_word: dict[str, list[LearnedName]] = {}
    for name in live:
        by_word.setdefault(name.word, []).append(name)
    found = []
    for word, names in sorted(by_word.items()):
        settled = [name for name in names if name.stage == "country"]
        people = {person for name in settled for person in _supporters(name, _use(uses, name))}
        done = any(name.stage == "everywhere" for name in names)
        same = len({name.target for name in names}) == 1
        if (done or not same or len(settled) < settings.everywhere_countries
                or len(people) < settings.everywhere_people
                or blocks.anywhere(word) or _disputed(word, names[0].target, uses)):
            continue
        before = next((name for name in names if name.country is None), None)
        after = settled[0].model_copy(update={"country": None, "stage": "everywhere", "people": len(people),
                                              "since": day})
        found.append(Move(before, after, f"{len(settled)} countries and {len(people)} different people use "
                                         "it the same way"))
    return found


def _use(uses: Mapping[Place, WordUse], name: LearnedName) -> WordUse:
    return uses.get(name.place) or WordUse(*name.place)


def _disputed(word: str, target: str, uses: Mapping[Place, WordUse]) -> bool:
    """Did anybody, anywhere, mean something else by it?"""
    return any(meaning != target for (used_word, _), use in uses.items() if used_word == word
               for meaning in [*use.meant.values(), *use.corrected.values()])


def first_trial(item: Item, target: str, settings: Settings, day: str) -> LearnedName:
    """A new name for its first few people."""
    return LearnedName(word=item.word, typed=item.typed, target=target, country=item.country, stage="trial",
                       percent=settings.trial_steps[0], people=item.agreeing, since=day, item=item.family)
