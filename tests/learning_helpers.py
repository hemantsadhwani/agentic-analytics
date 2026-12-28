"""Shared by the learning-loop tests: the invented crowd's stage with a few people on it.

The stage is the evaluation's own (``eval/learning_crowd.py``): the real product with a clock a test
can move, SQL written by code, and a drafter that agrees with whatever people said.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentic_reporting.learning import steps
from agentic_reporting.learning.approvals import Yes
from agentic_reporting.learning.library import YESES, Library
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.signals import day_of
from eval.learning_crowd import CodeSQL, Models, ScriptedDrafter, Stage, make_stage, say

MONTH = 31 * 86400
GERMANS = [f"g{number}" for number in range(8)]
UMSATZ: dict[str, Any] = {
    "id": "w1", "word": "umsatz", "country": "Germany", "true": True, "people": GERMANS,
    "ask": ["What was {word} in Germany in 2013?"], "then": ["What were total sales in Germany in 2013?"]}
SPLIT_PHRASE = "TTC sales"
ASK = "What was umsatz in Germany in 2013?"
KNOWN = "What were total sales in Germany in 2013?"


class CountingDrafter(ScriptedDrafter):
    """Agrees with the people, and counts its calls."""

    calls = 0

    def complete(self, **call: Any) -> Any:
        self.calls += 1
        return super().complete(**call)


def small_stage(folder: Path, *words: dict[str, Any], drafter: Any = None) -> Stage:
    crowd = {"starts": "2027-01-01", "person_key": "a test key", "words": list(words or (UMSATZ,))}
    drafter = drafter or CountingDrafter(crowd, honest=False)
    stage = make_stage(crowd, Models(CodeSQL(), drafter), folder)
    stage.job.asker = None                             # the paid questions have their own tests
    return stage


def ask_and_explain(stage: Stage, people: list[str], ask: str = ASK, then: str = KNOWN,
                    word: dict[str, Any] = UMSATZ) -> None:
    """Each person uses the word, is not understood, and asks again in known words."""
    for person in people:
        if not say(stage, person, word, ask).answer.learned:
            say(stage, person, word, then)


def person(stage: Stage) -> Library:
    """The library as a person's command has it: the only one that may say yes."""
    return Library(stage.job.blobs, for_a_person=True)


def say_yes_to_all(stage: Stage) -> list[str]:
    """Somebody who says yes to everything, so that only the other safeguards can stop a word."""
    waiting = stage.job.library.waiting()
    for word in waiting:
        person(stage).say_yes(word.id, by="Asha", day=day_of(stage.now[0]), why="a test")
    return [word.typed for word in waiting]


def run_with_yes(stage: Stage, run: str) -> dict[str, Any]:
    """A run, a yes to every word that waits, and the next run, on the same day. The state of the second."""
    steps.run_all(stage.job, run)
    say_yes_to_all(stage)
    return steps.run_all(stage.job, f"{run}-after-yes")


def learn_umsatz(stage: Stage) -> None:
    """A yes, a trial, a wider trial, then everybody who asks about Germany."""
    for month in range(1, 4):
        ask_and_explain(stage, GERMANS)
        run_with_yes(stage, f"month-{month}")
        stage.now[0] += MONTH


def yes_to(name: LearnedName) -> Yes:
    return Yes(word=name.word, typed=name.typed, country=name.country, target=name.target,
               everywhere=name.stage == "everywhere", by="Asha", day="2027-01-01", why="a test")


def approve(library: Library, *names: LearnedName) -> None:
    """A yes for each name, as if a person had answered."""
    library._change(YESES, Yes, add=map(yes_to, names))


def release(stage: Stage, *names: LearnedName) -> None:
    """Put names live without a run. Each gets its yes first."""
    approve(stage.library, *names)
    live = stage.library.pointer().version
    stage.library.release(NamesVersion(version=0, run=f"test-{live}", day="2027-01-01", based_on=live,
                                       why="a test", names=names))
