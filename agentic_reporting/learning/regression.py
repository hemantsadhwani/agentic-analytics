"""Does the product still understand every test question in exactly the same way? Code only, free.

``understanding`` writes down every decision code takes about a question before any model runs. The test
asks every free golden question twice, with today's learned names and with the new ones, and compares.
The new names are tested as if everybody everywhere already saw them, so a trial cannot hide a clash.

The golden questions do not hold a new word, so three things are asked with the word put in: a sales
question must read like the same question in known words, and a question about a document must stay
one, in the open document questions and in a few of our own.

The held-out and sealed question sets are not here: they are for measuring a release, once.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from agentic_reporting.learning import reading
from agentic_reporting.learning.grouping import Place
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.targets import Vocabulary, phrase
from agentic_reporting.learning.understanding import fully_read, understanding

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
DOCUMENT_FILES = ("rag_questions_adventureworks.json", "ingest_questions_adventureworks.json")
DOCUMENT_QUESTIONS = ("What does the price list say about {}{}?", "Which document explains {}{}?",
                      "Which document explains how {} is counted{}?",
                      "What do the data notes say about {}{}?", "Is there a policy on {}{}?",
                      "Summarise the document about {}{}")


def questions_folder() -> Path:
    return Path(os.environ.get("LEARNING_TEST_QUESTIONS") or DEFAULT_FOLDER)


def open_questions(folder: Path | None = None, only: tuple[str, ...] | None = None) -> list[str]:
    """Every open golden question, once. A missing file is an error: a smaller test is not a test."""
    found: dict[str, None] = {}
    for file, group, field in QUESTION_FILES:
        if only is not None and file not in only:
            continue
        data = json.loads(((folder or questions_folder()) / file).read_text(encoding="utf-8"))
        for case in data[group]:
            if case.get("split") in OPEN_SPLITS:
                found[case[field]] = None
    return list(found)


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
    document_questions: tuple[str, ...] = ()

    def _reader(self, names: Iterable[LearnedName]) -> reading.PersonalNames:
        return reading.PersonalNames(as_version(names), self.policy)

    def changed(self, before: Iterable[LearnedName], after: Iterable[LearnedName]) -> dict[Place, str]:
        """(word, country) → the first test question that is read differently with ``after``."""
        before, after = list(before), list(after)
        old, new = self._reader(before), self._reader(after)
        blamed: dict[Place, str] = {}
        for question in self.questions:
            was, now = old.read(question, self.vocabulary), new.read(question, self.vocabulary)
            if understanding(was.question, self.vocabulary) == understanding(now.question, self.vocabulary) \
                    and (was.choice is None) == (now.choice is None):
                continue
            places = {(used.word, used.country) for used in now.used if used not in was.used}
            if now.choice is not None:             # this word makes the product ask back
                places = {name.place for name in after if name.word == now.choice.word and name not in before}
            for place in places or {name.place for name in after if name not in before}:
                blamed.setdefault(place, question)
        return blamed

    def clash_with_documents(self, name: LearnedName) -> str | None:
        """The first question about a document that the new word would turn into a sales question. Of the
        golden ones, those count that hold a word the sales side does not know: such a word is what makes
        them a document's question, whatever else they name."""
        reader, place = self._reader([name]), f" in {name.country}" if name.country else ""
        asked = [frame.format(name.typed, place) for frame in DOCUMENT_QUESTIONS]
        asked += [f"{question.rstrip(' ?.')}, and what about {name.typed}{place}?" for question
                  in self.document_questions if not fully_read(question, self.vocabulary)]
        for question in asked:
            read = reader.read(question, self.vocabulary).question
            if self._metrics(read) != self._metrics(question):
                return question
        return None

    def _metrics(self, question: str) -> list[str]:
        return list(understanding(question, self.vocabulary)["metrics"])

    def reads_as_its_target(self, name: LearnedName) -> bool:
        """A question with the new word is understood exactly as the same question in known words."""
        place = f" in {name.country}" if name.country else ""
        frames = ("What was {} in 2013{}?", "Show me {}{} by month in 2012")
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
            if wanted["left_over"]:
                return False
        return True
