"""What a person meant by a word, told by what they did next. Code only.

    "What was sell-in in France in 2013?"           not understood: sell-in
    "What were reseller sales in France in 2013?"   answered
    → by "sell-in" this person meant metric:reseller_sales

Both questions are read into their parts by the code every follow-up goes through
(``followup.parse``). They must be the same question in every part except one: the measure that was
missing, or one name that was missing. Then that part is what the unknown word meant. Any other
difference (another year, another place, two new names) says nothing, and nothing is saved. Nor is
anything saved when the first question held a second unknown word, or when it would still not be
fully understood with the meaning put in the word's place.

A correction is only believed when the person says so AND names the other meaning: "no, I meant gross
margin ..." right after an answer that used a learned word, or "remember that umsatz means gross
margin". Without a meaning the product knows, an objection counts only when it names the learned word
itself, in any of its spellings, and says that it is wrong or means something else: "umsatz does not mean
that", "wrong, umsatz means the shop takings". Its meaning is then empty. "No, I meant my boss wants this"
and "no, that is wrong" may be about anything, so they count for nothing.

**The product's own suggestion proves less.** Somebody who clicks on it chose the nearest guess, so the
product could teach itself. It counts, because every word now waits for a person's yes, but it is kept as an
event of its own (``took``), and the paper says how many people did no more than that. And it only counts for
a measure or a kind of product, never for a shop, a place or one single product.

**A person who only leaves a word out explains nothing.** "VAT-inclusive sales", then "total sales": the
product had read "sales" as total sales already.
"""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting import followup, memory
from agentic_reporting.learning.targets import (
    Vocabulary,
    meaning_of,
    metric_id,
    phrase,
    split_value,
    value_id,
)
from agentic_reporting.learning.terms import with_its_measure
from agentic_reporting.learning.understanding import fully_read, understanding
from agentic_reporting.learning.words import (
    KEY_PIECE,
    MAX_WORDS,
    TypedWord,
    bare,
    find_word,
    only_unknown,
    stands_alone,
    stands_as_a_term,
    word_key,
)

# "No, ..." with its comma, or "I meant ...". Not "No discount this time, ...".
_CORRECTION = re.compile(r"^\W*(?:(?:no|nope|wrong)\s*[,.;:!-]|(?:no\s+)?i\s+(?:meant|mean)\b|not\s+that\b|"
                         r"(?:no\s+)?that(?:['’]?s|\s+is)\s+(?:wrong|not)\b)", re.IGNORECASE)


# A message that speaks about the learned word. "#" stands where the word was typed (``_marked``).
_NOT = r"(?:\s+not|n['’]t)"
_SAYS_IT_IS_WRONG = re.compile(
    rf"#\s+(?:(?:do|does|did){_NOT}\s+mean\b|(?:is|was|are|were){_NOT}\s+(?:right|the\s+same)\b|"
    r"(?:is|was|are|were)\s+(?:wrong|different|another|something\s+else)\b|never\s+means?\b)|"
    r"\bnot\s+(?:what\s+(?:we\s+call\s+)?#|#\s+(?:as|the\s+way)\b)|\bthat(?:['’]?s|\s+is)\s+not\s+#\W*$",
    re.IGNORECASE)
_SAYS_IT_IS_NOT = re.compile(rf"#\s+(?:is|was|are|were){_NOT}\s+(.+)", re.IGNORECASE)
_SAYS_WHAT_IT_MEANS = re.compile(
    r"(?<!what )#\s+(?:means|meant)\s+(.+)|\bby\s+#\s+(?:i|we)\s+(?:meant|mean)\s+(.+)", re.IGNORECASE)
NOTHING_KNOWN = ""                 # the meaning of an objection that names nothing the product knows


def _marked(message: str, word: str) -> str:
    """The message with "#" for the word, in every spelling with the same letters, and for quotes round it."""
    if "#" not in word:
        message = message.replace("#", " ")
    pieces = [(m.start(), m.end()) for m in KEY_PIECE.finditer(message)]
    wanted, marked, done = bare(word), "", 0
    for first, (start, _) in enumerate(pieces):
        ends = (end for _, end in pieces[first:first + MAX_WORDS]
                if bare(message[start:end]) == wanted and stands_alone(message, start, end))
        if start >= done and (end := next(ends, None)) is not None:
            marked, done = f"{marked}{message[done:start]}#", end
    return re.sub(r"['\"‘’“”]*#['\"‘’“”]*(?=\W|$)", "#", marked + message[done:])


def was_offered(said: str, options: list[dict[str, Any]] | None) -> bool:
    """Is this message one of the options the product offered with its last answer?"""
    return any(word_key(option.get("rephrase") or "") == word_key(said) for option in options or [])


def may_be_taken(target: str, columns: frozenset[str]) -> bool:
    """Does a click on our own suggestion count for this target? ``columns``: ``suggestions_teach``."""
    column, _ = split_value(target)
    return not column or column in columns


def _names(slots: followup.Slots) -> set[str]:
    return {value_id(match.column, match.value) for match in slots.values}


def explained(asked: str, unknown: list[str], said: str,
              vocabulary: Vocabulary) -> tuple[TypedWord, str] | None:
    """(the one unknown word of ``asked``, the target it stands for), judged by ``said``; else None."""
    word = only_unknown(asked, unknown)
    if word is None:
        return None
    meant = _stands_for(asked, word, _meant(asked, said, vocabulary), said, vocabulary)
    if meant is not None:
        return word, meant
    term = with_its_measure(asked, word, vocabulary)
    if term is None or _same_reading(asked, said, vocabulary):
        return None
    without = asked[:term.start] + asked[term.end:]
    meant = _stands_for(asked, term, _meant(without, said, vocabulary), said, vocabulary)
    return (term, meant) if meant is not None else None


def _stands_for(asked: str, term: TypedWord, meant: str | None, said: str,
                vocabulary: Vocabulary) -> str | None:
    """``meant``, when the question is fully understood with it in the term's place; else None."""
    if meant is None or not stands_as_a_term(asked, term) or find_word(said, term.key) is not None:
        return None
    known = phrase(meant, vocabulary)
    if known is None or not fully_read(asked[:term.start] + known + asked[term.end:], vocabulary):
        return None
    return meant


def _same_reading(asked: str, said: str, vocabulary: Vocabulary) -> bool:
    """Did the person only leave the unknown word out? Then what they said is what was read before."""
    before = followup.parse(asked, vocabulary.schema, vocabulary.index)
    after = followup.parse(said, vocabulary.schema, vocabulary.index)
    return (before is None or after is None
            or (before.metric == after.metric and _names(before) == _names(after)))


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


def objects(message: str, used: dict[str, Any], asked: str, vocabulary: Vocabulary) -> bool:
    """Does this message name the learned word (``used``, as the answer kept it) and say that it is wrong or
    means something else? ``asked``: the question the word was read in. A question says nothing, and a
    message that names another year, place or grouping may be about that."""
    said = _marked(message, used["typed"])
    if "#" not in said or said.rstrip().endswith("?") or _names_another_thing(message, asked, vocabulary):
        return False
    if _SAYS_IT_IS_WRONG.search(said):
        return True
    if (denied := _SAYS_IT_IS_NOT.search(said)) is not None:
        return _reads_as(denied.group(1), used["target"], vocabulary)
    told = _SAYS_WHAT_IT_MEANS.search(said)
    if told is None:
        return False
    meaning = told.group(1) or told.group(2)
    return bool(understanding(meaning, vocabulary)["left_over"]) and \
        not _reads_as(meaning, used["target"], vocabulary)


def _reads_as(text: str, target: str, vocabulary: Vocabulary) -> bool:
    """Do these words name exactly this known thing?"""
    slots = followup.parse(text, vocabulary.schema, vocabulary.index)
    if slots is None:
        return False
    return target in _names(slots) or (slots.metric is not None and metric_id(slots.metric) == target)


def _names_another_thing(message: str, asked: str, vocabulary: Vocabulary) -> bool:
    now = followup.parse(message, vocabulary.schema, vocabulary.index)
    before = followup.parse(asked, vocabulary.schema, vocabulary.index)
    if now is None or before is None:
        return True                                                 # not readable: it proves nothing
    read = understanding(message, vocabulary)
    return bool((now.time and now.time != before.time) or _names(now) - _names(before) or read["dimensions"]
                or read["grain"])


def taught_by_command(message: str, vocabulary: Vocabulary) -> tuple[str, str | None] | None:
    """("sell out", its target) from "remember that sell-out means ..."; None for any other message."""
    command = memory.parse_command(message)
    if command is None or command.kind != "remember":
        return None
    return word_key(command.phrase), meaning_of(command.target, vocabulary)
