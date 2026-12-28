"""One month of the invented crowd: people talk, the job runs, and a person answers for every word that waits.

The person answers through the same two functions as the commands ``yes`` and ``no``. Every answer is written
down here too, by the evaluation, so ``live_without_a_yes`` can check the product's own rule from outside: it
does not ask the product whether a word had a yes.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.learning import steps
from agentic_reporting.learning.approvals import Waiting
from agentic_reporting.learning.library import Library
from agentic_reporting.learning.signals import day_of
from agentic_reporting.learning.words import bare, word_key
from eval.learning_crowd import Stage, talk
from eval.learning_people import Answer

DAY = 86400
MONTH = 31 * DAY


def run_name(month: int) -> str:
    return f"month-{month}"


def play_month(stage: Stage, month: int) -> dict[str, Any]:
    """Everybody asks, the job runs twice (the second time must change nothing), a person answers."""
    for word in stage.crowd["words"]:
        talk(stage, word)
    stage.now[0] += MONTH - DAY
    state = steps.run_all(stage.job, run_name(month))
    again = steps.run_all(stage.job, run_name(month))
    answers = _answered(stage, month)
    stage.answers += answers
    stage.now[0] += DAY
    return {"month": month, **state, "repeat_is_the_same": again == state, "a_person_was_asked": len(answers),
            "said_yes": sum(answer["yes"] for answer in answers)}


def _answered(stage: Stage, month: int) -> list[dict[str, Any]]:
    """Each word that waits, answered once."""
    library, rows = Library(stage.job.blobs, for_a_person=True), []
    words = library.waiting()
    on_a_page = _all_at_once(stage.person, month, words)
    for word in sorted(words, key=lambda word: on_a_page[word.id].yes) if on_a_page else words:   # a no wins
        if all(word.id != still.id for still in library.waiting()):
            continue                                     # a no to one spelling answered for this one too
        said = on_a_page[word.id] if on_a_page else stage.person.answer(word)
        say = library.say_yes if said.yes else library.say_no
        say(word.id, by=stage.person.name, day=day_of(stage.now[0]), why=said.why)
        rows.append({"month": month, "id": word.id, "typed": word.typed, "country": word.country,
                     "everywhere": word.everywhere, "target": word.target, "yes": said.yes, "why": said.why,
                     "paper": word.paper})
    return rows


def _all_at_once(person: Any, month: int, words: list[Waiting]) -> dict[str, Answer]:
    """The owner answers a whole month on one page (``learning_owner.py``). The stand-ins do not."""
    return person.answer_all(month, words) if words and hasattr(person, "answer_all") else {}


def live_without_a_yes(stage: Stage) -> list[str]:
    """Every name in any version that the person of this evaluation never said yes to."""
    said = {(row["typed"], row["country"], row["everywhere"], row["target"])
            for row in stage.answers if row["yes"]}
    return sorted({f"version {number}: {name.typed}" for number in stage.library.numbers()
                   for name in stage.library.version(number).names
                   if (name.typed, name.country, name.stage == "everywhere", name.target) not in said})


def keys_of(word: dict[str, Any]) -> set[str]:
    """Every spelling of a word of the crowd, as the product compares them."""
    return {word_key(typed) for typed in [word["word"], *word.get("typed", {}).values()]}


def stands_for(typed: str, word: dict[str, Any]) -> bool:
    """Is this typed word that word of the crowd? A FALSE word is also found inside a longer phrase: "TTC"
    in "TTC figure"."""
    key, keys = word_key(typed), keys_of(word)
    return key in keys or (not word.get("true") and _holds(key, keys))


def _holds(phrase: str, keys: set[str]) -> bool:
    """Do some neighbouring words of ``phrase`` (its key) have the letters of one of ``keys``?"""
    parts, wanted = phrase.split(), {bare(key) for key in keys}
    return any(bare(" ".join(parts[start:end])) in wanted
               for start in range(len(parts)) for end in range(start + 1, len(parts) + 1))


def answers_about(stage: Stage, word: dict[str, Any]) -> list[dict[str, Any]]:
    """What the person said about one word of the crowd, without the paper."""
    return [{field: row[field] for field in ("month", "typed", "country", "target", "yes", "why")}
            for row in stage.answers
            if row["country"] in (word["country"], None) and stands_for(row["typed"], word)]


def how_the_person_did(words: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts over the words of the crowd (their verdicts): how often was the person right?"""
    counts: dict[str, Any] = {}
    for kind, wanted in (("true", True), ("false", False)):
        asked = [word for word in words if word["true"] is wanted and word["a_person_said"]]
        yes = [word for word in asked if any(row["yes"] for row in word["a_person_said"])]
        counts[f"{kind}_words_asked_about"] = len(asked)
        counts[f"yes_to_{kind}_words"] = len(yes)
    return counts
