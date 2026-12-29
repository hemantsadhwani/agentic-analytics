"""Which words of a question stand for the one thing the product did not understand. Code only.

    "What were D2C orders in Canada?"        unknown: "D2C"               the term: "D2C orders"
    "How many units of bidons and cages?"    unknown: "bidons", "cages"   the term: "bidons and cages"
    "What was top line in France?"           unknown: nothing at all      the term: "top line"

A person means the whole term by it, so the whole term is what can be learned (``corrections.py``). In the
third proof only the unknown words themselves were looked at, and such terms were lost (ADR-0046).
"""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting import followup
from agentic_reporting.learning.targets import Vocabulary
from agentic_reporting.learning.words import MAX_WORDS, TypedWord, typed_words, unknown_phrases
from agentic_reporting.schema_graph import tokens

_JOINS = re.compile(r"\s+(?:and|&)\s+", re.IGNORECASE)     # not "of": "salary of <somebody>" is no term
_OF = re.compile(r"\b(?:of|for)\b", re.IGNORECASE)
# What is asked for, in a question that asks for a measure: "What was TOP LINE in ...?"
_ASKED_FOR = re.compile(
    r"^\W*(?:what(?:['’]s|\s+(?:was|were|is|are))|how\s+much|show(?:\s+me)?|give\s+me)\s+"
    r"(?:(?:the|our|total)\s+)*(\S+(?:\s+\S+){0,3}?)"
    r"(?=\s+(?:in|for|during|by|per|from|between|since|over|last|this)\s|\s*[?.!]*\s*$)", re.IGNORECASE)


def not_understood(answer: Any, vocabulary: Vocabulary) -> list[str]:
    """The terms of this answer's question that the product did not understand, as the person typed them."""
    if not answer.unknown and answer.status != "not_understood":
        return []
    found = _joined(answer.question, unknown_phrases(answer.question, answer.unknown or []))
    whole = _asked_for(answer.question, vocabulary) if len(found) < 2 else None
    if whole is not None and all(whole.start <= term.start and term.end <= whole.end for term in found):
        return [whole.text]
    return [term.text for term in found]


def _joined(question: str, phrases: list[TypedWord]) -> list[TypedWord]:
    """Unknown phrases with only "and" between them are one term."""
    terms: list[TypedWord] = []
    for word in phrases:
        if terms and _JOINS.fullmatch(question[terms[-1].end:word.start]):
            start = terms.pop().start
            word = TypedWord(question[start:word.end], start, word.end)
        terms.append(word)
    return terms


def _asked_for(question: str, vocabulary: Vocabulary) -> TypedWord | None:
    """All the words that stand where the measure should stand, when the question has no measure: the product
    may know "top" and "line", and still not "top line"."""
    read = followup.parse(question, vocabulary.schema, vocabulary.index)
    if read is None or read.metric is not None or read.ambiguous:
        return None
    found = _ASKED_FOR.match(question)
    if found is None or not tokens(found.group(1)) or _OF.search(found.group(1)):
        return None
    start, end = found.span(1)
    if any(first < end and start < last for first, last in read.spans):       # a name the product knows
        return None
    return TypedWord(found.group(1), start, end)


def with_its_measure(question: str, word: TypedWord, vocabulary: Vocabulary) -> TypedWord | None:
    """The unknown word together with the known measure words next to it: "D2C" → "D2C orders". None when no
    measure word stands there."""
    read = followup.parse(question, vocabulary.schema, vocabulary.index)
    if read is None or read.metric is None:
        return None
    measure = set(read.metric_words)
    typed = typed_words(question)
    inside = [place for place, one in enumerate(typed) if word.start <= one.start and one.end <= word.end]
    if not inside:
        return None
    first, last = inside[0], inside[-1]
    while first > 0 and _is_next(question, typed[first - 1], typed[first], measure):
        first -= 1
    while last + 1 < len(typed) and _is_next(question, typed[last + 1], typed[last], measure):
        last += 1
    if (first, last) == (inside[0], inside[-1]) or last - first + 1 > MAX_WORDS:
        return None
    start, end = typed[first].start, typed[last].end
    return TypedWord(question[start:end], start, end)


def _is_next(question: str, near: TypedWord, term: TypedWord, measure: set[str]) -> bool:
    """Is ``near`` one of the measure's words, with nothing but a space between it and the term?"""
    between = question[min(near.end, term.end):max(near.start, term.start)]
    stems = set(tokens(near.text)) - {"total"}
    return between.isspace() and bool(stems) and stems <= measure
