"""Understood as: how the question's words were read, said in plain words. No LLM.

    h = hierarchy(db, idx)
    lines = understood(lr, matches, tr, two, h)
    # [{"words": "profit", "meaning": "Total gross margin (USD)",
    #   "detail": '"Profit" here means gross margin: ...', "source": "governed metric"},
    #  {"words": "mountain bikes", "meaning": "Mountain Bikes",
    #   "detail": "product subcategory · part of Bikes (product category) · 32 products",
    #   "source": "ontology"},
    #  {"words": "this quarter", "meaning": "2013-10-01 to 2013-12-28",
    #   "detail": "...", "source": "time rule"}]

Why it exists: the answer path already decides what every word means before any model call
(``schema_graph.link`` picks the governed metric, ``values`` turns names into exact filters,
``timeframe`` turns time words into dates). That work was shown only as a list of assumptions
under "Show the work". These lines put the same decisions next to the answer, one per word
group, each naming where the meaning came from:

* **governed metric**: the word matched a metric or one of its synonyms in ``specs/metrics.yaml``;
* **ontology**: the name is a value of an entity column (``specs/entities.yaml``). The
  line says what kind of thing it is, what it rolls up to and how many things roll up to it.
  The roll-ups are the ``broader`` links of the entities file, the same links the ontology
  writes as ``skos:broader`` (``data/ontology/``). A parent is shown only when the value has
  exactly one. (Until 10 Dec 2026 this source was labelled "knowledge graph"; the lines are
  computed from the entities file over the warehouse, never read from Neptune, so the label
  now names where the meaning comes from.)
* **governed dimension**: the word matched a ``dimensions:`` entry in ``specs/metrics.yaml``
  ("category" is the product category), the column the answer is grouped by;
* **time rule**: the time words and the dates code gave them, anchored on the data's last date,
  and a time grouping ("by year": one row per calendar year).

**What it reads.** Distinct pairs of entity columns already listed in ``specs/entities.yaml``,
over the read-only connection, and the pairs the value index already holds. No measures, no
keys, no other column: the same governance boundary as ``values``.

Nothing here changes an answer. The lines describe decisions already taken; they are built
after linking and never fed back into it.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting.core.providers.model_names import shown_name
from agentic_reporting.core.text import quote_identifier
from agentic_reporting.data.query import connect_ro
from agentic_reporting.data.schema_graph import tokens
from agentic_reporting.data.values import DEFAULT_ENTITIES, MAX_PAIRS, ValueIndex

MAX_UP = 4                 # roll-up levels shown for one name
_MATCHED_RE = re.compile(r"matched '(.+)'")
_READ_AS_RE = re.compile(r"^'(.+?)' read as (.+)$")
_PAREN_RE = re.compile(r"\s*\(.*?\)")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")

Key = tuple[str, str]      # (column, value)


@dataclass
class Hierarchy:
    """The roll-ups between entity values: who is part of whom, and how many parts each has."""
    labels: dict[str, str] = field(default_factory=dict)             # column → label
    parents: dict[Key, set[Key]] = field(default_factory=dict)       # value → what it is part of
    parts: dict[Key, dict[str, set[str]]] = field(default_factory=dict)  # value → child column → names

    def chain(self, column: str, value: str) -> list[Key]:
        """Up the roll-up while there is exactly one parent: subcategory, then category."""
        out: list[Key] = []
        key = (column, value)
        for _ in range(MAX_UP):
            ps = self.parents.get(key, set())
            if len(ps) != 1:
                break
            key = next(iter(ps))
            out.append(key)
        return out

    def count(self, column: str, value: str) -> tuple[int, str] | None:
        """How many things roll up to this value, counted on its first child kind."""
        for child_col, names in self.parts.get((column, value), {}).items():
            return len(names), self.labels[child_col]
        return None


_CACHE: dict[tuple[str, float, str], Hierarchy] = {}


def hierarchy(db: str | Path, idx: ValueIndex,
              entities_path: str | Path = DEFAULT_ENTITIES) -> Hierarchy:
    """Built once per database file. Reads only pairs of listed entity columns."""
    p = Path(db).resolve()
    key = (str(p), p.stat().st_mtime, str(entities_path))
    if key not in _CACHE:
        _CACHE[key] = build_hierarchy(p, idx, entities_path)
    return _CACHE[key]


def safe_hierarchy(db: str | Path | None, idx: ValueIndex | None) -> Hierarchy | None:
    """The roll-ups, or None. The lines describe decisions already taken, so a failure to
    read the roll-ups costs the roll-ups, never the answer."""
    if db is None or idx is None:
        return None
    try:
        return hierarchy(db, idx)
    except (sqlite3.Error, OSError, KeyError):
        return None


def build_hierarchy(db: str | Path, idx: ValueIndex,
                    entities_path: str | Path = DEFAULT_ENTITIES) -> Hierarchy:
    spec = yaml.safe_load(Path(entities_path).read_text(encoding="utf-8")) or {}
    known = {e.column for e in idx.entities}
    h = Hierarchy(labels={e.column: e.label for e in idx.entities})
    links: list[tuple[str, str, bool]] = []       # (child column, parent column, is roll-up)
    for e in spec.get("entities", []):
        if e["column"] not in known:
            continue
        if e.get("broader") in known:
            links.append((e["column"], e["broader"], True))
        for r in e.get("relations", []):
            if r.get("functional") and r.get("to") in known:
                links.append((e["column"], r["to"], False))
    conn = connect_ro(db)
    try:
        for child, parent, rollup in links:
            for x, y in _pairs(conn, idx, child, parent):
                if rollup:
                    h.parents.setdefault((child, x), set()).add((parent, y))
                h.parts.setdefault((parent, y), defaultdict(set))[child].add(x)
    finally:
        conn.close()
    return h


def _pairs(conn: Any, idx: ValueIndex, child: str, parent: str) -> list[tuple[str, str]]:
    """(child value, parent value): same table → one read; two tables → the value index's
    foreign-key pairs. Two tables with no foreign key between them give nothing."""
    (ct, cc), (pt, pc) = child.split(".", 1), parent.split(".", 1)
    if ct != pt:
        return idx.pairs.get((child, parent), [])
    child_name, parent_name = quote_identifier(cc), quote_identifier(pc)
    rows = conn.execute(
        f"SELECT DISTINCT {child_name}, {parent_name} FROM {quote_identifier(ct)} "
        f"WHERE {child_name} IS NOT NULL AND {parent_name} IS NOT NULL LIMIT {MAX_PAIRS}").fetchall()
    return [(str(x), str(y)) for x, y in rows]


def _plain(label: str) -> str:
    return _PAREN_RE.sub("", label).strip()


def _plural(label: str, n: int) -> str:
    label = _plain(label)
    if n == 1:
        return label
    if " or " in label:                       # "state or province" → "states or provinces"
        return " or ".join(_plural(w, n) for w in label.split(" or "))
    return label[:-1] + "ies" if label.endswith("y") else label + "s"


def _first_sentence(text: str) -> str:
    text = " ".join(str(text).split())
    m = re.search(r"(?<=[a-z0-9)])\.\s", text)
    return text[:m.start() + 1] if m else text


def entity_line(m: Any, h: Hierarchy | None) -> dict[str, str]:
    """One name: what kind of thing it is, what it is part of, how many things are in it."""
    parts = [_plain(m.label)]
    if h is not None:
        up = h.chain(m.column, m.value)
        if up:
            parts.append("part of " + ", then ".join(
                f"{v} ({_plain(h.labels[c])})" for c, v in up))
        n = h.count(m.column, m.value)
        if n:
            parts.append(f"{n[0]} {_plural(n[1], n[0])}")
    return {"words": m.phrase, "meaning": m.value, "detail": " · ".join(parts),
            "source": "ontology"}


def _own_words(question: str, phrase: str, label: str = "") -> str:
    """The user's own words behind a metric match: "sales", where the metric phrase that
    matched was "total sales" (the linker drops "total"). A clarifying choice keeps the
    user's word and says it was their choice: "margin (your choice)"."""
    if phrase == "chosen by the user":
        own = _own_words(question, label) if label else ""
        return f"{own} (your choice)" if own and own != label else "your choice"
    want = set(tokens(phrase))
    words = [w.lower() for w in _WORD_RE.findall(question) if set(tokens(w)) & want]
    return " ".join(dict.fromkeys(words)) or phrase   # once each: "sales ... sales territory"


MODEL_READING = "model reading, checked"     # the question reader (ADR-0032)


def metric_line(lr: Any) -> dict[str, str] | None:
    if not lr.metrics:
        return None
    name = lr.metrics[0]
    d = lr.metric_definitions[name]
    if lr.evidence.get(f"metric:{name}") == MODEL_READING:
        return {"words": "", "meaning": d["label"],
                "detail": _first_sentence(d.get("description", "")), "source": MODEL_READING}
    hit = _MATCHED_RE.search(lr.evidence.get(f"metric:{name}", ""))
    return {"words": _own_words(lr.question, hit.group(1), re.sub(r"\(.*?\)", "", d["label"]))
            if hit else "", "meaning": d["label"],
            "detail": _first_sentence(d.get("description", "")), "source": "governed metric"}


_ANCHOR_RE = re.compile(r"\bthe anchor('s)?(?=\W|$)")


def _rule(text: str) -> str:
    """A time rule in a reader's words: "the anchor" is the data's last date."""
    def say(m: re.Match[str]) -> str:
        if not m.group(1):
            return "the last date in the data"
        if m.end() == len(text):          # "the calendar month before the anchor's"
            return "the one holding the last date in the data"
        return "the data's latest"
    return _ANCHOR_RE.sub(say, text.replace("the anchor day", "the anchor"))


def time_lines(tr: Any, two: Any = None) -> list[dict[str, str]]:
    out = []
    if tr is not None:
        out.append({"words": tr.phrase or "no dates in the question", "meaning": tr.label,
                    "detail": _rule(tr.rule), "source": "time rule"})
    if two is not None:
        out.append({"words": two.words, "meaning": two.second.label, "detail": _rule(two.rule),
                    "source": "time rule"})
    return out


def dimension_lines(lr: Any) -> list[dict[str, str]]:
    """Each governed group-by word: "category" → product category, and its column."""
    return [{"words": "" if d.get("source") == MODEL_READING
             else _own_words(lr.question, d["phrase"]), "meaning": d["label"],
             "detail": f"grouped by {d['column']}",
             "source": d.get("source", "governed dimension")}
            for d in getattr(lr, "dimensions", None) or []]


def reader_line(reading: Any) -> dict[str, str]:
    """The first line of an answer the question reader made possible: which model read the
    words, and that code checked the reading before any SQL was written (ADR-0032)."""
    rank = reading.request.rank if reading.request else None
    return {"words": "the whole question", "meaning": "read by our fine-tuned small model",
            "detail": f"{shown_name(reading.model)}; code checked every name, value, date"
                      + (", ranking" if rank else "") + " and join, then wrote the SQL",
            "source": MODEL_READING}


def grain_lines(lr: Any) -> list[dict[str, str]]:
    g = getattr(lr, "time_grain", None)
    if not g:
        return []
    return [{"words": g["phrase"], "meaning": f"each calendar {g['unit']}",
             "detail": f"one row per {g['unit']}: {g['expression']}", "source": "time rule"}]


def understood(lr: Any, matches: list[Any], tr: Any = None, two: Any = None,
               h: Hierarchy | None = None) -> list[dict[str, str]]:
    """Metric first, then the group-by words, each name in the order asked, then the dates."""
    first = metric_line(lr)
    return (([first] if first else []) + dimension_lines(lr)
            + [entity_line(m, h) for m in matches] + time_lines(tr, two) + grain_lines(lr))


def note_line(note: str | None, source: str = "time rule") -> list[dict[str, str]]:
    """A line from an existing "'words' read as meaning" note (the forecast route's time note)."""
    hit = _READ_AS_RE.match(note or "")
    if not hit:
        return []
    return [{"words": hit.group(1), "meaning": hit.group(2), "detail": "", "source": source}]
