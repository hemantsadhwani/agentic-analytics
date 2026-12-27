"""What a person meant by a word, told by what they did next. Code only.

    "What was sell-out in France in 2013?"          not understood: sell-out
    "What were reseller sales in France in 2013?"   answered
    → by "sell-out" this person meant metric:reseller_sales

Both questions are read into their parts by the code every follow-up goes through
(``followup.parse``). They must be the same question in every part except one: the measure that was
missing, or one name that was missing. Then that part is what the unknown word meant. Picking a
suggested option gives the same pair of questions, so it needs no rule of its own. Any other
difference (another year, another place, two new names) says nothing, and nothing is saved.

A correction is only believed when the person says so: "no, I meant internet sales ..." right after
an answer that used a learned word, or "remember that sell-out means internet sales".
"""

from __future__ import annotations

import re

from agentic_reporting import followup, memory
from agentic_reporting.learning.targets import Vocabulary, meaning_of, metric_id, value_id
from agentic_reporting.learning.words import find_word, word_key

_CORRECTION = re.compile(r"^\W*(?:no|nope|wrong|not\s+that|that(?:['’]?s|\s+is)\s+(?:wrong|not)|"
                         r"i\s+(?:meant|mean))\b", re.IGNORECASE)


def _names(slots: followup.Slots) -> set[str]:
    return {value_id(match.column, match.value) for match in slots.values}


def what_was_meant(asked: str, unknown: list[str], said: str, vocabulary: Vocabulary) -> str | None:
    """The target the one unknown word of ``asked`` stands for, judged by ``said``; else None."""
    if len(unknown) != 1 or find_word(said, word_key(unknown[0])) is not None:
        return None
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
