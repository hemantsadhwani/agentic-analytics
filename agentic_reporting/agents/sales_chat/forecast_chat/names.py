"""Step 2, understand in code: the category, the territory and the unit, or a plain refusal."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.words import _time_words, _without_spans, not_understood
from agentic_reporting.agents.sales_chat.forecast_chat.time_words import NEXT_RE
from agentic_reporting.core.text import join_with_and
from agentic_reporting.data.schema_graph import link, stem, tokens

CATEGORY = "DimProductCategory.EnglishProductCategoryName"
TERRITORY = "DimSalesTerritory.SalesTerritoryRegion"
KEYS = {CATEGORY: "category", TERRITORY: "territory"}     # the two names a series is keyed by
UNIT_METRIC = "total_units"
# Words this route understands besides names and time phrases (so they are not "unknown").
VOCAB = set(tokens(
    "forecast forecasts forecasted forecasting predict predicted prediction predictions "
    "projection projections projected expect expected expecting outlook demand next upcoming "
    "coming ahead accuracy accurate error errors good well explain explained why driver "
    "drivers series actual actuals backtest you sell sold selling be will going"))


@dataclass
class Understood:
    """What code read from the question: the resolved names and the words that are left."""
    resolved: dict[str, Any]           # tool-argument names → values code found
    notes: list[str]                   # how each name was read, for the assumptions
    rest: str                          # the question's words without the names
    names: list[Any] = field(default_factory=list)   # the value matches behind ``resolved``


def understand(question: str, g: Any, idx: Any) -> Understood | ChatAnswer:
    """Names, the unit and unknown words; a refusal or an ask-back as a ``ChatAnswer``."""
    matches = idx.match(question)
    if bad := [m for m in matches if m.column not in KEYS]:
        return refuse_names(question, bad, idx)
    found: dict[str, list[Any]] = {}
    for m in matches:
        found.setdefault(KEYS[m.column], []).append(m)
    if any(len({m.value for m in ms}) > 1 for ms in found.values()):
        return ChatAnswer("refused", question, "Ask about one category and one territory at a "
                          "time: each forecast is one series.", route="forecast")
    rest = _without_spans(question, [(m.start, m.end) for m in matches])
    nxt = NEXT_RE.search(rest)
    explained = idx.explained(matches) | VOCAB | _time_words(rest)
    explained |= set(tokens(nxt.group(0))) if nxt else set()
    lr = link(question, g, filter_columns=[m.column for m in matches], explained_words=explained)
    if lr.clarify or (lr.metrics and lr.metrics[0] != UNIT_METRIC):
        return refuse_unit(question, lr)
    if lr.unexplained:
        out = not_understood(question, lr, idx)
        out.route = "forecast"
        return out
    cat = found["category"][0] if "category" in found else None
    ter = found["territory"][0] if "territory" in found else None
    return Understood(series_slots(cat and cat.value, ter and ter.value),
                      [name_note(m) for m in (cat, ter) if m], rest,
                      [m for m in (cat, ter) if m])


def series_slots(category: str | None, territory: str | None) -> dict[str, Any]:
    """The level that fits the names, the names, and the series id when one exists.
    A territory alone has no series of its own (``contracts.series_id`` refuses it)."""
    from forecasting.contracts import series_id
    level = "category_territory" if territory else "category" if category else "total"
    out: dict[str, Any] = {"level": level}
    if category:
        out["category"] = category
    if territory:
        out["territory"] = territory
    if category or not territory:
        out["series_id"] = series_id(category, territory)
    return out


def name_note(m: Any) -> str:
    """How one name was read, and what else the same words could mean, for the assumptions."""
    note = f"'{m.phrase}' read as {m.label} = {m.value!r}"
    return note + "".join(f" (the same words are also a {a})" for a in m.alternatives)


def refuse_names(question: str, bad: list[Any], idx: Any) -> ChatAnswer:
    """Names that are not a category or a region: refuse, naming each one. The rephrase swaps
    EVERY such name for its parent, and is offered only when each has exactly one: a rephrase
    that fixes one name and keeps another would only be refused again."""
    them = "it" if len(bad) == 1 else "them"
    text = ("Forecasts exist by product category and by sales territory region only. "
            + join_with_and([f"{m.value} is a {m.label}" for m in bad]) + f", so there is no forecast "
            f"for {them}.")
    parents = [parent_key(idx, m.column, m.value) for m in bad]
    for m, parent in zip(bad, parents, strict=True):
        if parent:
            text += f" {m.value} belongs to the {idx.label(parent[0])} {parent[1]}."
    if not all(parents):
        return ChatAnswer("refused", question, text, route="forecast")
    rephrase = question
    for m, (_, value) in zip(bad, parents, strict=True):
        rephrase = swap_phrase(rephrase, m.phrase, value)
    label = " · ".join(f"{value} ({idx.label(col)})" for col, value in parents)
    return ChatAnswer("refused", question, text, route="forecast",
                      options=[{"label": label, "rephrase": rephrase}])


def parent_key(idx: Any, column: str, value: str, hops: int = 3) -> tuple[str, str] | None:
    """Walk up the value hierarchy the value index already holds (``belongs_to`` pairs, read
    from foreign keys) to a category or a region. Only one parent counts; several is no offer."""
    frontier = {(column, value)}
    for _ in range(hops):
        frontier = {(b, y) for (a, b), rows in idx.pairs.items() for c, v in frontier
                    if a == c for x, y in rows if x == v}
        hits = {(c, v) for c, v in frontier if c in KEYS}
        if hits or not frontier:
            return hits.pop() if len(hits) == 1 else None
    return None


def swap_phrase(question: str, phrase: str, new: str) -> str:
    """Replace the user's words for ``phrase`` ("mountain bikes") with ``new``, any case."""
    pattern = r"\W+".join(re.escape(w) for w in phrase.split())
    return re.sub(rf"(?<!\w){pattern}(?!\w)", new, question, count=1, flags=re.I)


def refuse_unit(question: str, lr: Any) -> ChatAnswer:
    """The forecasts are units sold; a money or channel word is refused, with a rephrase."""
    if lr.clarify:
        label, words = lr.clarify["phrase"], set(tokens(lr.clarify["phrase"]))
    else:
        d = lr.metric_definitions[lr.metrics[0]]
        label = d["label"]
        words = set(tokens(lr.evidence.get(f"metric:{lr.metrics[0]}", "").removeprefix("matched ")))
    text = (f"Forecasts are in units sold (internet and reseller orders together), not "
            f"{label}. I will not turn a units forecast into another measure.")
    rephrase = swap_words(question, words, "units")
    options = [{"label": "units sold", "rephrase": rephrase}] if rephrase != question else []
    return ChatAnswer("refused", question, text, options=options, route="forecast")


def swap_words(question: str, stems: set[str], new: str) -> str:
    """Replace the first run of words whose stem is in ``stems`` ("gross margin") with ``new``."""
    hits = [m for m in re.finditer(r"[A-Za-z]+", question) if stem(m.group(0).lower()) in stems]
    if not hits:
        return question
    end = hits[0].end()
    for m in hits[1:]:
        if question[end:m.start()].strip():
            break
        end = m.end()
    return question[:hits[0].start()] + new + question[end:]
