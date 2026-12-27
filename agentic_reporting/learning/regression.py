"""Does the product still understand every test question in exactly the same way? Code only, free.

``understanding`` writes down every decision code takes about a question before any model runs: which
route it takes, the metric, the names, the dates, the groupings, the words left over. The test asks
every free golden question twice, with today's learned names and with the new ones, and compares.
The new names are tested as if everybody everywhere already saw them, so a trial cannot hide a clash.

The held-out and sealed question sets are not here: they are for measuring a release, once.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from agentic_reporting import chat, forecast_chat, graph_chat
from agentic_reporting.investigate.gate import is_why
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.reading import PersonalNames
from agentic_reporting.learning.targets import Vocabulary, phrase
from agentic_reporting.schema_graph import link
from agentic_reporting.timeframe import resolve, resolve_two, time_grain
from agentic_reporting.values import filters_from

DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / "eval" / "datasets" / "golden"
# (file, the list in it, the question's field). Only free, open sets.
QUESTION_FILES = (
    ("chat_questions_adventureworks.json", "questions", "question"),
    ("chat_plain_dev_adventureworks.json", "questions", "question"),
    ("chat_forecast_questions.json", "questions", "question"),
    ("cypher_questions_adventureworks.json", "questions", "question"),
    ("rag_questions_adventureworks.json", "questions", "question"),
    ("ingest_questions_adventureworks.json", "questions", "q"),
    ("investigate_questions_adventureworks.json", "cases", "question"),
    ("investigate_hard_questions_adventureworks.json", "cases", "question"),
)
OPEN_SPLITS = (None, "dev", "dev_hard")            # a question of another split is held out
_ANCHOR = date(2013, 11, 29)                       # any fixed day: the same one on both sides


def questions_folder() -> Path:
    return Path(os.environ.get("LEARNING_TEST_QUESTIONS") or DEFAULT_FOLDER)


def open_questions(folder: Path | None = None) -> list[str]:
    """Every open golden question, once. A missing file is an error: a smaller test is not a test."""
    found: dict[str, None] = {}
    for file, group, field in QUESTION_FILES:
        data = json.loads(((folder or questions_folder()) / file).read_text(encoding="utf-8"))
        for case in data[group]:
            if case.get("split") in OPEN_SPLITS:
                found[case[field]] = None
    return list(found)


def understanding(question: str, vocabulary: Vocabulary) -> dict[str, Any]:
    """What code decides about a question, as plain data that can be compared."""
    matches = vocabulary.index.match(question)
    rest = chat._without_spans(question, [(m.start, m.end) for m in matches])
    explained = vocabulary.index.explained(matches) | chat._time_words(rest)
    explained |= {m.group(1) for m in chat._TOP_N_RE.finditer(question)}
    read = link(question, vocabulary.schema, filter_columns=[m.column for m in matches],
                explained_words=explained)
    period, periods, grain = resolve(rest, _ANCHOR), resolve_two(rest, _ANCHOR), time_grain(rest)
    return {"text": question, "forecast": forecast_chat.is_forecast_question(question),
            "graph": graph_chat.is_graph_question(question), "why": is_why(question),
            "metrics": read.metrics, "ties": read.metric_ties, "clarify": read.clarify,
            "tables": read.tables, "dimensions": read.dimensions, "unreachable": read.unreachable,
            "filters": filters_from(matches), "left_over": read.unexplained,
            "period": period.to_dict() if period else None, "grain": grain.phrase if grain else None,
            "periods": [periods.primary.to_dict(), periods.second.to_dict()] if periods else None}


def seen_by_all(names: Iterable[LearnedName]) -> tuple[LearnedName, ...]:
    """The names as if the trial were over: the hardest test."""
    return tuple(name.model_copy(update={"stage": "country" if name.country else "everywhere"})
                 for name in names)


def as_version(names: Iterable[LearnedName]) -> NamesVersion:
    """A version that is only read here and never stored."""
    return NamesVersion(version=0, run="test", day="", based_on=0, why="test", names=seen_by_all(names))


@dataclass(frozen=True)
class Tester:
    """Compares two versions of the learned names over the test questions."""

    vocabulary: Vocabulary
    policy: Policy
    questions: tuple[str, ...]

    def _reader(self, names: Iterable[LearnedName]) -> PersonalNames:
        return PersonalNames(as_version(names), self.policy)

    def changed(self, before: Iterable[LearnedName], after: Iterable[LearnedName]) -> dict[str, str]:
        """word → the first test question that is read differently with ``after``."""
        old, new = self._reader(before), self._reader(after)
        blamed: dict[str, str] = {}
        for question in self.questions:
            was, now = old.read(question, self.vocabulary), new.read(question, self.vocabulary)
            if understanding(was.question, self.vocabulary) == understanding(now.question, self.vocabulary) \
                    and (was.choice is None) == (now.choice is None):
                continue
            words = {used.word for used in now.used} - {used.word for used in was.used}
            if now.choice is not None:             # this word makes the product ask back
                words = {now.choice.word}
            for word in words or {name.word for name in after}:
                blamed.setdefault(word, question)
        return blamed

    def reads_as_its_target(self, name: LearnedName) -> bool:
        """A question with the new word is understood exactly as the same question in known words."""
        place = f" in {name.country}" if name.country else ""
        frames = ("What was {} in 2013{}?", "How much {} did we sell{} last month?")
        if name.target.startswith("value:"):
            frames = ("What were total sales of {}{} in 2013?", "How many units of {}{} in 2012?")
        reader, said = self._reader([name]), phrase(name.target, self.vocabulary)
        if said is None:
            return False
        for frame in frames:
            read = reader.read(frame.format(name.typed, place), self.vocabulary)
            wanted = understanding(frame.format(said, place), self.vocabulary)
            if len(read.used) != 1 or understanding(read.question, self.vocabulary) != wanted:
                return False
            if frame == frames[0] and wanted["left_over"]:
                return False
        return True


# --- a few questions on the real model ---------------------------------------------------------------

def paid_questions(count: int, folder: Path | None = None) -> list[str]:
    """``count`` golden chat questions with a number for an answer, spread over the whole set."""
    file = (folder or questions_folder()) / QUESTION_FILES[0][0]
    data = json.loads(file.read_text(encoding="utf-8"))["questions"]
    answered = [case["question"] for case in data if case["expected_status"] == "answered"]
    if count <= 0 or not answered:
        return []
    step = max(1, len(answered) // count)
    return answered[::step][:count]


def ask_for_rows(question: str, names: PersonalNames, vocabulary: Vocabulary,
                 provider: Any) -> tuple[list[Any], float]:
    """The answer's status and rows on the real model, and what it cost. The sentence is not compared:
    a model may say the same number in other words."""
    answer = chat.ask(question, vocabulary.db, provider, options=chat.AskOptions(learned=names))
    return [answer.status, answer.rows], answer.cost_usd
