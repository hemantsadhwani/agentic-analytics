"""Shared by the learning-loop tests: the invented crowd's stage with a few people on it.

The stage is the evaluation's own (``eval/learning_crowd.py``): the real product with a clock a test
can move, SQL written by code, and a drafter that agrees with whatever people said.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.learning import steps
from agentic_reporting.learning.names import LearnedName, NamesVersion
from eval.learning_crowd import CodeSQL, Models, ScriptedDrafter, Stage, make_stage, say

MONTH = 31 * 86400
GERMANS = [f"g{number}" for number in range(8)]
UMSATZ: dict[str, Any] = {
    "id": "w1", "word": "umsatz", "country": "Germany", "true": True, "people": GERMANS,
    "ask": ["What was {word} in Germany in 2013?"], "then": ["What were total sales in Germany in 2013?"]}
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
    stage = make_stage(crowd, Models(CodeSQL(), drafter, FakeEmbedder()), folder)
    stage.job.asker = None                             # the paid questions have their own tests
    return stage


def ask_and_explain(stage: Stage, people: list[str], ask: str = ASK, then: str = KNOWN,
                    word: dict[str, Any] = UMSATZ) -> None:
    """Each person uses the word, is not understood, and asks again in known words."""
    for person in people:
        if not say(stage, person, word, ask).answer.learned:
            say(stage, person, word, then)


def learn_umsatz(stage: Stage) -> None:
    """Three runs: a trial, a wider trial, then everybody who asks about Germany."""
    for month in range(1, 4):
        ask_and_explain(stage, GERMANS)
        steps.run_all(stage.job, f"month-{month}")
        stage.now[0] += MONTH


def release(stage: Stage, *names: LearnedName) -> None:
    """Put names live without a run."""
    live = stage.library.pointer().version
    stage.library.release(NamesVersion(version=0, run=f"test-{live}", day="2027-01-01", based_on=live,
                                       why="a test", names=names))
