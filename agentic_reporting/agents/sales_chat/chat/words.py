"""The question's words: which ones code understood, and what to say about the rest."""

from __future__ import annotations

import re
from datetime import date

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.timeframe import (
    resolve,
    resolve_two,
    time_grain,
)
from agentic_reporting.data.schema_graph import (
    LinkResult,
    tokens,
)
from agentic_reporting.data.values import ValueIndex

_TOP_N_RE = re.compile(r"\b(?:top|bottom|first|best|worst|largest|smallest)\s+(\d{1,3})\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")


def _without_spans(question: str, spans: list[tuple[int, int]]) -> str:
    """The question's words with the value matches removed (so "Discount-2002" is no year)."""
    words = _WORD_RE.findall(question.lower())
    return " ".join(w for i, w in enumerate(words) if not any(a <= i < b for a, b in spans))


def _time_words(rest: str) -> set[str]:
    """Word stems the time rules understand (only which words; the dates come later)."""
    probe, two = resolve(rest, date(2000, 1, 1)), resolve_two(rest, date(2000, 1, 1))
    grain = time_grain(rest)
    return (set(tokens(probe.phrase) if probe else ()) | set(tokens(two.words) if two else ())
            | set(tokens(grain.phrase) if grain else ()))


def _unexplained_phrases(question: str, unexplained: list[str]) -> list[str]:
    """Group the unexplained stems back into the user's own words: "Atlas Laptop", "North"."""
    bad = set(unexplained)
    phrases, cur = [], []
    for w in _WORD_RE.findall(question):
        if set(tokens(w)) & bad:
            cur.append(w)
        elif cur:
            phrases.append(" ".join(cur))
            cur = []
    if cur:
        phrases.append(" ".join(cur))
    return [p.strip() for p in phrases if p.strip()]


# A word right after the unknown name says what kind of thing it is: "the North region" is a
# place, so the options are places only (not "Shorts", a subcategory that merely looks alike).
_PLACE_WORDS = frozenset({"region", "regions", "country", "countries", "territory",
                          "territories", "state", "states", "province", "provinces", "area"})


def _slot_kind(question: str, phrase: str) -> str | None:
    """"Territory" when the phrase is followed by a place word in the question, else None."""
    m = re.search(re.escape(phrase) + r"\s+(\w+)", question, flags=re.I)
    return "Territory" if m and m.group(1).lower() in _PLACE_WORDS else None


def not_understood(question: str, lr: LinkResult, idx: ValueIndex) -> ChatAnswer:
    """Words that matched nothing stop the run, with the closest known values as options."""
    parts, options = [], []
    for phrase in _unexplained_phrases(question, lr.unexplained):
        sugg = idx.suggest(phrase, kind=_slot_kind(question, phrase))
        if sugg:
            parts.append(f"'{phrase}' (closest: "
                         + "; ".join(f"{s['value']} ({s['label']})" for s in sugg) + ")")
            options += [{"label": f"{s['value']} ({s['label']})",
                         "rephrase": re.sub(re.escape(phrase), s["value"], question,
                                            flags=re.I)} for s in sugg]
        else:
            parts.append(f"'{phrase}' (nothing similar in this data)")
    return ChatAnswer("not_understood", question,
                      "I could not match " + ", ".join(parts) + ". I will not guess, "
                      "because a word I ignore would be a filter I drop.", options=options)
