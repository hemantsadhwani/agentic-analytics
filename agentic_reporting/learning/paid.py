"""The paid test: a question WITH the new word on the chat's own model, against the same question in known
words. One pair at a time, and each word stands or falls alone.

    "What was umsatz in Germany in 2013?"        with the new word learned
    "What was total sales in Germany in 2013?"   the same, in words the product knows

Both must be answered, with the same rows. The word is replaced before a model sees the question
(``reading.py``), so this proves the way there: the word is found in a real question, takes the right
route, and brings the number the known words bring. It does not show that the model knows the word,
and it does not need to.

**A model may answer one question in two ways.** So a pair that differs is asked once more, both halves.
Only a second difference refuses the word, and only that word. A pair says nothing when the model is
away for one half, or has no answer to the known half. When no pair says anything, the word is not
refused either: nothing is known about it, and it waits for the next run.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agentic_reporting import chat
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.reading import PersonalNames
from agentic_reporting.learning.targets import METRIC, Vocabulary, phrase

METRIC_QUESTIONS = ("What was {}{} in 2013?", "What was {}{} in 2012?", "Show me {}{} by month in 2013",
                    "What was {}{} by product category in 2013?")
VALUE_QUESTIONS = ("What were total sales of {}{} in 2013?", "How many units of {}{} in 2012?",
                   "What was total gross margin of {}{} in 2013?", "Total sales of {}{} by month in 2013")
DIFFERENCES = 2                    # so many differing pairs of one question refuse a word
TRIES = 3                          # of one question: a pair that says nothing is asked again too

Verdict = Literal["same", "different", "not answered", "cap"]


class PaidResult(BaseModel):
    """What one word's questions showed. ``not answered`` and ``cap`` (the money ran out): nothing is known,
    so the word is not tested and waits."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    verdict: Verdict
    question: str
    cost_usd: float

    @property
    def refusal(self) -> str:
        return f"the real model gave another answer than with the known words, two times: {self.question}"


class _CapReached(Exception):
    pass


def ask_for_rows(question: str, names: PersonalNames | None, vocabulary: Vocabulary,
                 provider: Any) -> tuple[list[Any], float]:
    """The answer's status and rows on the real model, and what it cost. The sentence is not compared:
    a model may say the same number in other words."""
    answer = chat.ask(question, vocabulary.db, provider, options=chat.AskOptions(learned=names))
    return [answer.status, answer.rows], answer.cost_usd


def questions_for(name: LearnedName, vocabulary: Vocabulary) -> list[tuple[str, str]]:
    """(with the new word, in known words), most telling first."""
    known = phrase(name.target, vocabulary) or ""
    place = f" in {name.country}" if name.country else ""
    frames = METRIC_QUESTIONS if name.target.startswith(f"{METRIC}:") else VALUE_QUESTIONS
    return [(frame.format(name.typed, place), frame.format(known, place)) for frame in frames]


class PaidTest:
    """Asks for one word at a time and adds up the money. ``may_spend(spent)`` is asked before every
    single call, with the real cost so far."""

    def __init__(self, names: PersonalNames, vocabulary: Vocabulary, asker: Any,
                 may_spend: Callable[[float], bool]) -> None:
        self.names, self.vocabulary, self.asker, self.may_spend = names, vocabulary, asker, may_spend
        self.spent = 0.0

    def _ask(self, question: str) -> list[Any]:
        if not self.may_spend(self.spent):
            raise _CapReached
        rows, cost = ask_for_rows(question, self.names, self.vocabulary, self.asker)
        self.spent += cost
        return rows

    def _pair(self, with_word: str, known: str) -> Verdict:
        differences = 0
        for _ in range(TRIES):
            wanted, got = self._ask(known), self._ask(with_word)
            if not _says_something(wanted) or got[0] == "unavailable":
                continue
            if got == wanted:
                return "same"
            differences += 1
            if differences == DIFFERENCES:
                return "different"
        return "not answered"

    def word(self, name: LearnedName, count: int) -> PaidResult:
        """Up to ``count`` answered pairs; the first that differs decides."""
        before, done, last = self.spent, 0, ""
        for with_word, known in questions_for(name, self.vocabulary):
            last = with_word
            try:
                verdict = self._pair(with_word, known)
            except _CapReached:
                return self._result("cap", last, before)
            if verdict == "different":
                return self._result("different", last, before)
            done += verdict == "same"
            if done == count:
                break
        return self._result("same" if done else "not answered", last, before)

    def _result(self, verdict: Verdict, question: str, before: float) -> PaidResult:
        return PaidResult(verdict=verdict, question=question, cost_usd=round(self.spent - before, 8))


def _says_something(answer: list[Any]) -> bool:
    status, rows = answer
    return status == "answered" and any(cell is not None for row in rows for cell in row)
