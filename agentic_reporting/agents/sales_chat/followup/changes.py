"""Rules 2b and 2c: swap a value, the time phrase or the metric words inside the last question."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agentic_reporting.agents.sales_chat.followup.options import FILLER
from agentic_reporting.agents.sales_chat.followup.slots import (
    Slots,
    add_before_end,
    locate_stems,
    locate_words,
    overlaps,
    words_at,
)
from agentic_reporting.agents.sales_chat.timeframe import MONTHS

# A message that starts like this is meant to lean on the last question.
CUE_RE = re.compile(r"^\W*(?:and|also|then|now|instead|plus|what\s+about|how\s+about|"
                    r"what\s+of|same\s+for|same\s+but|vs|versus)\b", re.I)


def leftover(message: str, ms: Slots, skip: tuple[int, int] | None = None) -> list[str]:
    """The message's words that are not its value, its time phrase or ``skip``."""
    ws = words_at(message) or []
    out = [w for w, s, e in ws if not overlaps((s, e), ms.spans)
           and not (skip and overlaps((s, e), [skip]))]
    if ms.time:                       # take the time words out once, in order
        tw = ms.time.split()
        for i in range(len(out) - len(tw) + 1):
            if out[i:i + len(tw)] == tw:
                return out[:i] + out[i + len(tw):]
    return out


def slot_shaped(message: str, ms: Slots) -> bool:
    """True for a 2b follow-up: a value or a time phrase, no metric, and only filler words besides."""
    return (ms.metric is None and ms.ambiguous is None and bool(ms.values or ms.time)
            and set(leftover(message, ms)) <= FILLER)


def metric_shaped(message: str, ms: Slots) -> tuple[int, int] | None:
    """The message's metric words if it is a 2c follow-up, else None. A word with two
    meanings ("and margin?") counts: the rewritten question then asks back, as it would."""
    if not CUE_RE.match(message) or not (ms.metric or ms.ambiguous) or ms.values or ms.time:
        return None
    span = locate_stems(message, ms.metric_words, [])
    if span and set(leftover(message, ms, span)) <= FILLER:
        return span
    return None


def _with_in(phrase: str, before: str) -> str:
    """"2012" after "France" reads badly: put "in" before a bare year, quarter or month."""
    first = phrase.split()[0]
    bare = first.isdigit() or first in MONTHS or re.fullmatch(r"q[1-4]", first) is not None
    prev = (before.split() or [""])[-1].lower()
    return f"in {phrase}" if bare and prev not in ("in", "during", "for", "of") else phrase


@dataclass
class _SlotChanges:
    """Rule 2b's changes to the last question: (start, end, new text) edits, and phrases to add
    at its end."""
    edits: list[tuple[int, int, str]] = field(default_factory=list)
    adds: list[str] = field(default_factory=list)


def _change_values(ps: Slots, ms: Slots, changes: _SlotChanges) -> bool:
    """Each value in the message replaces the last question's value of the same column, or is
    added. False when that is not safe to decide."""
    cols = [m.column for m in ms.values]
    if len(cols) != len(set(cols)):
        return False                  # two values of one column: which one replaces what?
    for m in ms.values:
        same = [i for i, p in enumerate(ps.values) if p.column == m.column]
        if len(same) > 1:
            return False              # the last question named two of them
        if same:
            changes.edits.append((*ps.spans[same[0]], m.value))
        else:
            changes.adds.append(f", for {m.value}")
    return True


def _change_time(prev: str, ps: Slots, message: str, ms: Slots, changes: _SlotChanges) -> bool:
    """The message's time phrase replaces the last question's, or is added. False when it
    cannot be placed safely."""
    if ps.time_kind == "two" and ms.time_kind != "two":
        return False                  # which of the two periods would it replace?
    typed_at = locate_words(message, ms.time.split(), ms.spans)
    typed = message[typed_at[0]:typed_at[1]] if typed_at else ms.time
    if not ps.time:
        changes.adds.append(", " + _with_in(typed, ","))
        return True
    at = locate_words(prev, ps.time.split(), ps.spans)
    if at is None:
        return False                  # cannot find the old time words exactly: do not guess
    start = at[0]
    new_text = _with_in(typed, "")
    if new_text != typed and prev[:start].lower().endswith("the "):
        start -= 4                    # "in the last 10 days" → "in 2013", not "in the 2013"
    changes.edits.append((start, at[1], _with_in(typed, prev[:start])))
    return True


def _apply_edits(prev: str, edits: list[tuple[int, int, str]]) -> str | None:
    """``prev`` with each edit made, from the end backwards; None if two edits overlap."""
    edits = sorted(edits, reverse=True)
    for (s1, _, _), (_, e2, _) in zip(edits, edits[1:], strict=False):
        if e2 > s1:
            return None               # two edits touch the same words
    new = prev
    for s, e, text in edits:
        new = new[:s] + text + new[e:]
    return new


def change_slots(prev: str, ps: Slots, message: str, ms: Slots) -> str | None:
    """Rule 2b. The new question, or None if it cannot be done safely."""
    changes = _SlotChanges()
    if not _change_values(ps, ms, changes):
        return None
    if ms.time and not _change_time(prev, ps, message, ms, changes):
        return None
    new = _apply_edits(prev, changes.edits)
    if new is None:
        return None
    return add_before_end(new, "".join(changes.adds))


def change_metric(prev: str, ps: Slots, message: str, mspan: tuple[int, int]) -> str | None:
    """Rule 2c. The last question with its metric words swapped, or None."""
    at = locate_stems(prev, ps.metric_words, ps.spans)
    if at is None:
        return None                   # the old metric words are not one run: do not guess
    return prev[:at[0]] + message[mspan[0]:mspan[1]] + prev[at[1]:]
