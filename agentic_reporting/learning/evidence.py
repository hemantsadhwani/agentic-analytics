"""What a person meant by a word, told by what they did next. Code only.

    "What was sell-in in France in 2013?"           not understood: sell-in
    "What were reseller sales in France in 2013?"   answered
    → by "sell-in" this person meant metric:reseller_sales

Both questions are read into their parts by the code every follow-up goes through
(``followup.parse``). They must be the same question in every part except one: the measure that was
missing, or one name that was missing. Then that part is what the unknown word meant. Picking a
suggested option gives the same pair of questions, so it needs no rule of its own. Any other
difference (another year, another place, two new names) says nothing, and nothing is saved. Nor is
anything saved when the first question held a second unknown word, or when it would still not be
fully understood with the meaning put in the word's place.

A correction is only believed when the person says so AND names the other meaning: "no, I meant gross
margin ..." right after an answer that used a learned word, or "remember that umsatz means gross
margin". A bare "no" may be about anything, so it counts for nothing.
"""

from __future__ import annotations

import re

from agentic_reporting import followup, memory
from agentic_reporting.learning.targets import Vocabulary, meaning_of, metric_id, phrase, value_id
from agentic_reporting.learning.understanding import fully_read
from agentic_reporting.learning.words import (
    TypedWord,
    find_word,
    only_unknown,
    stands_as_a_term,
    word_key,
)

# "No, ..." with its comma, or "I meant ...". Not "No discount this time, ...".
_CORRECTION = re.compile(r"^\W*(?:(?:no|nope|wrong)\s*[,.;:!-]|(?:no\s+)?i\s+(?:meant|mean)\b|not\s+that\b|"
                         r"that(?:['’]?s|\s+is)\s+(?:wrong|not)\b)", re.IGNORECASE)


def _names(slots: followup.Slots) -> set[str]:
    return {value_id(match.column, match.value) for match in slots.values}


def explained(asked: str, unknown: list[str], said: str,
              vocabulary: Vocabulary) -> tuple[TypedWord, str] | None:
    """(the one unknown word of ``asked``, the target it stands for), judged by ``said``; else None."""
    word = only_unknown(asked, unknown)
    if word is None or not stands_as_a_term(asked, word) or find_word(said, word.key) is not None:
        return None
    meant = _meant(asked, said, vocabulary)
    known = phrase(meant, vocabulary) if meant is not None else None
    if known is None or not fully_read(asked[:word.start] + known + asked[word.end:], vocabulary):
        return None
    return word, str(meant)


def _meant(asked: str, said: str, vocabulary: Vocabulary) -> str | None:
    """The one part in which the two questions differ, as a target."""
    before = followup.parse(asked, vocabulary.schema, vocabulary.index)
    after = followup.parse(said, vocabulary.schema, vocabulary.index)
    if before is None or after is None or (before.time_kind, before.time) != (after.time_kind, after.time):
        return None
    if before.ambiguous or after.ambiguous or after.metric is None:
        return None
    new_names = _names(after) - _names(before)
    lost_names = _names(before) - _names(after)
    if before.metric is None and not new_names and not lost_names:
        return metric_id(after.metric)
    if before.metric == after.metric and len(new_names) == 1 and not lost_names:
        return new_names.pop()
    return None


def is_correction(message: str) -> bool:
    return _CORRECTION.match(message) is not None


def corrected_to(message: str, learned: str, vocabulary: Vocabulary) -> str | None:
    """What "no, I meant ..." points to, of the same kind as the ``learned`` target; None when the
    message says only that the reading was wrong."""
    slots = followup.parse(message, vocabulary.schema, vocabulary.index)
    if slots is None:
        return None
    if learned.startswith("metric:"):
        found = {metric_id(slots.metric)} if slots.metric else set()
    else:
        found = _names(slots)
    found.discard(learned)
    return found.pop() if len(found) == 1 else None


def taught_by_command(message: str, vocabulary: Vocabulary) -> tuple[str, str | None] | None:
    """("sell out", its target) from "remember that sell-out means ..."; None for any other message."""
    command = memory.parse_command(message)
    if command is None or command.kind != "remember":
        return None
    return word_key(command.phrase), meaning_of(command.target, vocabulary)
