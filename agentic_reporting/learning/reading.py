"""How a question is read with the learned names. Code only.

A learned name is a visible rewrite of the question, like a person's own saved word (ADR-0022):

    "What was sell-in in France in 2013?"  →  "What was reseller sales in France in 2013?"

**Who wins.** The governed vocabulary first: a word that means something today is never replaced,
even if it was learned before somebody added it to the specs. Then a person's own saved words, which
``session`` has already put in. Only what is left can be a learned name.

**Which country.** The meaning belongs to the country, not to the word alone. A question about France
gets France's meaning. A question about two countries that disagree, or about no country when only
some countries know the word, is not guessed: the product asks. A word people used without naming a
country counts only for questions that name none, until enough countries share it.

**Which question.** Only one the product then understands in full. "What does the price list say about
umsatz in Germany?" is about a document: with the known words put in it would become a sales question,
so it is left as it is and goes to the documents, as before.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.targets import Vocabulary, countries_in, label, phrase
from agentic_reporting.learning.understanding import fully_read as _fully_read
from agentic_reporting.learning.words import TypedWord, find_word, typed_as_one, word_key
from agentic_reporting.spec_digest import ontology_version

SOURCE = "learned name"


@dataclass(frozen=True)
class Used:
    """One learned name in one answer: kept with the answer and shown to the person."""

    word: str
    typed: str
    target: str
    label: str
    country: str | None
    stage: str
    people: int


@dataclass(frozen=True)
class Choice:
    """A word that means different things in different places: ask which one."""

    word: str
    typed: str
    options: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class Reading:
    question: str
    used: tuple[Used, ...] = ()
    choice: Choice | None = None


@dataclass(frozen=True)
class PersonalNames:
    """The learned names as one person sees them (``person``: a scrambled code, or None)."""

    names: NamesVersion
    policy: Policy
    person: str | None = None
    versions: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def of(cls, names: NamesVersion, policy: Policy, person: str | None) -> PersonalNames:
        versions = {"ontology": ontology_version(), "learned_names": names.version}
        return cls(names, policy, person, versions)

    def read(self, question: str, vocabulary: Vocabulary) -> Reading:
        """The question with every learned name replaced, or the choice to ask about."""
        read = self._read(question, vocabulary)
        said = read.choice.options[0]["rephrase"] if read.choice and read.choice.options else read.question
        if said != question and not _fully_read(said, vocabulary):
            return Reading(question)
        return read

    def _read(self, question: str, vocabulary: Vocabulary) -> Reading:
        by_word: dict[str, list[LearnedName]] = {}
        for name in self.names.names:
            if name.seen_by(self.person):
                by_word.setdefault(name.word, []).append(name)
        used: list[Used] = []
        for word in sorted(by_word, key=lambda key: -len(key.split())):          # the longest first
            as_one = all(typed_as_one(name.typed) for name in by_word[word])
            place = _replaceable(question, word, vocabulary, as_one)
            if place is None:
                continue
            countries = countries_in(question, vocabulary, self.policy.country_column)
            meanings = _meanings(by_word[word], countries)
            if len(meanings) > 1 or (meanings and not countries and meanings[0].country is not None):
                return Reading(question, choice=_choice(question, place, meanings, vocabulary))
            said = phrase(meanings[0].target, vocabulary) if meanings else None
            if said is None:
                continue
            question = question[:place.start] + said + question[place.end:]
            used.append(_use_of(meanings[0], place, vocabulary))
        return Reading(question, tuple(used))


def _replaceable(question: str, word: str, vocabulary: Vocabulary, as_one: bool) -> TypedWord | None:
    """Where the word stands, unless the vocabulary knows it today or it is part of a known name."""
    from agentic_reporting.learning.routing import meaning_today
    place = find_word(question, word, as_one=as_one)
    if place is None or meaning_today(word, vocabulary) is not None:
        return None
    for match in vocabulary.index.match(question):
        known = find_word(question, word_key(match.phrase), alone=False)
        if known is not None and known.start < place.end and place.start < known.end:
            return None
    return place


def _meanings(names: list[LearnedName], countries: list[str]) -> list[LearnedName]:
    """The different meanings that count for this question; none when a country it names has none."""
    here = {name.country: name for name in names}
    if countries:
        everywhere = here.get(None)
        if everywhere is not None and everywhere.stage != "everywhere":
            everywhere = None                        # taught without a country: not for this question
        found = [here.get(country) or everywhere for country in countries]
        if any(name is None for name in found):
            return []
    else:
        found = [here[None]] if None in here else list(here.values())
    distinct = {name.target: name for name in found if name is not None}
    return list(distinct.values())


def _choice(question: str, place: TypedWord, meanings: list[LearnedName], vocabulary: Vocabulary) -> Choice:
    options = []
    for name in meanings:
        said = phrase(name.target, vocabulary)
        if said is not None:
            where = f", as in {name.country}" if name.country else ""
            options.append({"label": f"{label(name.target, vocabulary)}{where}",
                            "rephrase": question[:place.start] + said + question[place.end:]})
    return Choice(meanings[0].word, place.text, tuple(options))


def _use_of(name: LearnedName, place: TypedWord, vocabulary: Vocabulary) -> Used:
    return Used(word=name.word, typed=place.text, target=name.target, label=label(name.target, vocabulary),
                country=name.country, stage=name.stage, people=name.people)


# --- on the answer --------------------------------------------------------------------------------

def _where(used: Used) -> str:
    return f"in {used.country}" if used.country else "in every country"


def note(used: Used) -> str:
    """The assumption a person reads first, with the way to object."""
    return (f"'{used.typed}' read as {used.label}: a name learned from how {used.people} people "
            f"{_where(used)} used it. Not what you mean? Say 'no, I meant' and a name I know, "
            f"or '{used.typed} does not mean that'")


def understood_line(used: Used, version: int) -> dict[str, str]:
    return {"words": used.typed, "meaning": used.label, "source": SOURCE,
            "detail": f"learned {_where(used)} from {used.people} people · learned names version {version}"}


def answer(question: str, db: str | Path, learned: PersonalNames, ask: Any) -> Any:
    """``ask(question)`` with the learned names put in; the answer says which were used, and carries
    the ontology version and the learned-names version."""
    from agentic_reporting.chat import ChatAnswer
    from agentic_reporting.learning.targets import vocabulary_of
    reading = learned.read(question, vocabulary_of(db))
    if reading.choice is not None:
        options = [dict(option) for option in reading.choice.options]
        out = ChatAnswer("clarify", question, f"'{reading.choice.typed}' does not mean the same "
                         "everywhere. Which one do you mean?", options=options)
    else:
        out = ask(reading.question)
    out.versions = dict(learned.versions)
    if reading.used:
        out.learned = [asdict(used) for used in reading.used]
        out.assumptions = [note(used) for used in reading.used] + out.assumptions
        out.understood = [understood_line(used, learned.names.version)
                          for used in reading.used] + out.understood
    return out
