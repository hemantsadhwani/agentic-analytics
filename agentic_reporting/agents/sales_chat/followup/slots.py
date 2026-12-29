"""What a question asks for (its values, time phrase and metric), and where each part sits in the text."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agentic_reporting.agents.sales_chat.forecast_chat import NEXT_RE
from agentic_reporting.agents.sales_chat.timeframe import resolve, resolve_two
from agentic_reporting.data.schema_graph import STOP, link, stem, tokens

WORD_RE = re.compile(r"[a-z0-9]+")
_PROBE = date(2000, 1, 1)      # time phrases are found by their words; the dates do not matter


@dataclass
class Slots:
    """What one question asks for, with where each part sits in the text."""
    values: list[Any] = field(default_factory=list)            # ValueMatch, in text order
    spans: list[tuple[int, int]] = field(default_factory=list)  # character span of each value
    time: str | None = None           # the time words, lower case: "last month"
    time_kind: str | None = None      # "one" period, "two" periods, or "next" (a forecast)
    metric: str | None = None         # the governed metric (or the one the user picked)
    metric_words: list[str] = field(default_factory=list)       # word stems that named it
    ambiguous: str | None = None      # a word with two meanings ("margin"), if no metric

    def key(self) -> tuple[Any, ...]:
        """Everything the re-check compares. Positions are left out on purpose."""
        return (sorted((m.column, m.value) for m in self.values), self.time_kind, self.time,
                self.metric, self.ambiguous)


def words_at(text: str) -> list[tuple[str, int, int]] | None:
    """(word, start, end) for each word, the same words the value index sees. ``None`` when
    lower-casing changes the text's length (rare letters): positions would not line up."""
    low = text.lower()
    if len(low) != len(text):
        return None
    return [(m.group(0), m.start(), m.end()) for m in WORD_RE.finditer(low)]


def parse(text: str, g: Any, idx: Any, metric: str | None = None) -> Slots | None:
    """Read ``text`` with the same code the pipeline uses. ``metric``: one the user picked."""
    ws = words_at(text)
    if ws is None:
        return None
    matches = idx.match(text)
    spans = [(ws[m.start][1], ws[m.end - 1][2]) for m in matches]
    taken = {i for m in matches for i in range(m.start, m.end)}
    rest = " ".join(w for i, (w, _, _) in enumerate(ws) if i not in taken)
    s = Slots(values=matches, spans=spans)
    if two := resolve_two(rest, _PROBE):
        s.time, s.time_kind = " ".join(two.words.split()), "two"
    elif tr := resolve(rest, _PROBE):
        s.time, s.time_kind = tr.phrase, "one"
    elif nx := NEXT_RE.search(rest):
        s.time, s.time_kind = " ".join(nx.group(0).lower().split()), "next"
    lr = link(rest, g)
    if lr.metrics:
        s.metric = lr.metrics[0]
        said = lr.evidence.get(f"metric:{s.metric}", "").removeprefix("matched ")
        s.metric_words = tokens(ast.literal_eval(said)) if said else []
    elif lr.clarify:
        s.ambiguous = lr.clarify["phrase"]
        s.metric_words = tokens(s.ambiguous)
    if metric:                      # the user chose the meaning: the word is settled
        s.metric, s.ambiguous = metric, None
    return s


def overlaps(a: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    """True if the span ``a`` shares a character with one of ``spans``."""
    return any(a[0] < e and s < a[1] for s, e in spans)


def locate_stems(text: str, stems: list[str], avoid: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The one place where ``stems`` (stop words skipped) sit next to each other in ``text``.
    None if they are not one run, or the run appears twice: never guess which."""
    ws = words_at(text) or []
    content = [(stem(w), s, e) for w, s, e in ws if w not in STOP]
    n = len(stems)
    hits = [(content[i][1], content[i + n - 1][2]) for i in range(len(content) - n + 1)
            if n and [c[0] for c in content[i:i + n]] == stems]
    hits = [h for h in hits if not overlaps(h, avoid)]
    return hits[0] if len(hits) == 1 else None


def locate_words(text: str, words: list[str], avoid: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The one place where these exact words follow each other in ``text`` (any case)."""
    ws = words_at(text) or []
    n = len(words)
    hits = [(ws[i][1], ws[i + n - 1][2]) for i in range(len(ws) - n + 1)
            if n and [w for w, _, _ in ws[i:i + n]] == words]
    hits = [h for h in hits if not overlaps(h, avoid)]
    return hits[0] if len(hits) == 1 else None


def add_before_end(text: str, addition: str) -> str:
    """``"Sales in 2013?"`` + ``", for France"`` → ``"Sales in 2013, for France?"``."""
    s = text.rstrip()
    if s and s[-1] in "?.!":
        return s[:-1].rstrip() + addition + s[-1]
    return s + addition
