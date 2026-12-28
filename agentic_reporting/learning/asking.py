"""What a person reads before they say yes or no to a word. Made by code, and built to help to say no.

In the second proof the people who typed "fixies" and the model were wrong together (ADR-0046). So this paper
does not say "8 of 8 agree, please confirm". It says what everybody would get, what the thing is NOT, why
the people behind the word may be wrong, and that a no costs little.

It holds no number from the sales data, no question that somebody typed, and nothing about who explained the
word: only counts. The example question is one of our own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting import understood
from agentic_reporting.learning import paid
from agentic_reporting.learning.approvals import Waiting, entry_id
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.papers import as_yaml, people_by_label
from agentic_reporting.learning.proposer import SMALL_LIST, Draft
from agentic_reporting.learning.targets import Vocabulary, label, meaning_of, metric_id, split_value
from agentic_reporting.learning.words import typed_words

HOW_TO_ANSWER = """Your answer decides what everybody there is told. Look for a reason to say no:
- Is the word only a part of the thing, a group of things, or something similar that is not sold here?
- Does it say more: with tax, before costs, only one season, only one kind of customer?
- Is it an instruction, a person's name or a joke?
- Do you know the word yourself, as people in that place use it? If not, look it up or ask somebody there.
Slang, a short form or a foreign word is no reason to say no. What counts is what people there mean by it.
People can only pick what this product has. If the right thing is missing, they all pick the nearest one.
Somebody who only took our own suggestion took the nearest thing that we offered. That proves less still.
The model was told what they picked, so its yes is no second opinion.
In doubt, say no. A no costs little: the product goes on saying that it does not know the word."""


@dataclass(frozen=True)
class Evidence:
    """Why the loop thinks so: counts of different people, and the model's draft, if one was needed."""

    meant: dict[str, int]                    # target → different people
    draft: Draft | None = None
    countries: tuple[str, ...] = ()          # for "every country": where the word is live already
    only_took: int = 0                       # people who only took the product's own suggestion


def waiting_word(name: LearnedName, evidence: Evidence, vocabulary: Vocabulary, day: str) -> Waiting:
    """The word as it is put before a person."""
    everywhere = name.stage == "everywhere"
    return Waiting(id=entry_id(name), word=name.word, typed=name.typed, country=name.country,
                   target=name.target, everywhere=everywhere, since=day,
                   paper=_paper(name, evidence, vocabulary))


def _paper(name: LearnedName, evidence: Evidence, vocabulary: Vocabulary) -> dict[str, Any]:
    with_word, known = paid.questions_for(name, vocabulary)[0]
    paper = {"word": name.typed, "who_gets_it": _who(name, evidence),
             "would_be_read_as": label(name.target, vocabulary), "which_is": _what_it_is(name, vocabulary),
             "it_is_not": _others(name.target, vocabulary),
             "example": {"somebody_asks": with_word, "and_gets_the_answer_to": known},
             "different_people_who_explained_it": sum(evidence.meant.values()),
             "what_they_picked": people_by_label(evidence.meant, vocabulary)}
    if evidence.only_took:
        paper["of_them_only_took_our_own_suggestion"] = evidence.only_took
    if len(parts := typed_words(name.typed)) > 1:
        paper["each_part_alone"] = {part.text: _known_as(part.text, vocabulary) for part in parts}
    if evidence.draft is not None:
        paper["in_english_the_model_says"] = evidence.draft.in_english
    return paper


def _who(name: LearnedName, evidence: Evidence) -> str:
    if name.stage == "everywhere":
        return f"everybody, in every country. It is live in {', '.join(evidence.countries)} already"
    if name.country is None:
        return f"people whose question names no country: {name.percent}% of the signed-in ones first"
    return (f"people who ask about {name.country}: {name.percent}% of the signed-in ones first, "
            "and everybody when it is used")


def _what_it_is(name: LearnedName, vocabulary: Vocabulary) -> str:
    column, value = split_value(name.target)
    if not column:
        return str(vocabulary.schema.nodes[name.target]["description"])
    places = understood.safe_hierarchy(vocabulary.db, vocabulary.index)
    above = [parent for _, parent in places.chain(column, value)] if places else []
    return f"one {vocabulary.index.label(column)}" + (f", part of {' > '.join(above)}" if above else "")


def _others(target: str, vocabulary: Vocabulary) -> list[str]:
    """What stands next to the thing: the other measures, or the other names of a short list."""
    column, value = split_value(target)
    if not column:
        return [node["label"] for _, node in vocabulary.schema.nodes(data=True)
                if node["kind"] == "metric" and metric_id(node["name"]) != target]
    names = vocabulary.index.values[column]
    places = understood.safe_hierarchy(vocabulary.db, vocabulary.index)
    if places and (above := places.chain(column, value)):
        names = sorted(places.parts[above[0]][column])           # only those of the same group
    return [name for name in names if name != value] if len(names) <= SMALL_LIST else []


def _known_as(part: str, vocabulary: Vocabulary) -> str:
    target = meaning_of(part, vocabulary)
    return label(target, vocabulary) if target else "the product does not know this"


def as_text(waiting: Waiting) -> str:
    """The paper as the person reads it, with the two commands that answer it."""
    command = f"python -m agentic_reporting.learning {{}} {waiting.id} --by \"YOUR NAME\" --why \"...\""
    return as_yaml(HOW_TO_ANSWER, waiting.paper | {
        "waits_since": waiting.since, "to_say_no": command.format("no"), "to_say_yes": command.format("yes")})
