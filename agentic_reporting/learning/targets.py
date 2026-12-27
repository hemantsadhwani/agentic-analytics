"""The things a word may point to: a governed metric, or a name in the data. No model.

A target is written as its id: ``metric:reseller_sales`` or
``value:DimProductSubcategory.EnglishProductSubcategoryName=Helmets``. An id that is not in the
catalogue does not exist, and nothing can be learned about it.

``phrase`` gives the words that are put in the question in place of the learned word. They must read
back, alone, to exactly this target with the code every question goes through
(``memory.resolve_target``). A target without such words cannot be learned.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from agentic_reporting import chat, memory, understood

METRIC, VALUE = "metric", "value"


@dataclass(frozen=True)
class Vocabulary:
    """What the product knows today: the schema graph, the value index and the file they came from."""

    db: Path
    schema: Any
    index: Any

    @cached_property
    def governed(self) -> set[str]:
        """The word stems of metrics, tables, columns and time."""
        return memory.governed_words(self.schema)

    @cached_property
    def name_parts(self) -> set[tuple[str, ...]]:
        """Every run of words inside a name in the data: "bottle" and "water bottle" are parts of
        "Water Bottle - 30 oz."."""
        parts: set[tuple[str, ...]] = set()
        for name in self.index.lookup:
            for first in range(len(name)):
                parts |= {name[first:last] for last in range(first + 1, len(name) + 1)}
        return parts


_VOCABULARIES: dict[int, Vocabulary] = {}


def vocabulary_of(db: str | Path) -> Vocabulary:
    """The vocabulary of a data file, made once for each value index (``chat.knowledge``)."""
    schema, index = chat.knowledge(db)
    known = _VOCABULARIES.get(id(index))
    if known is None or known.index is not index:
        known = _VOCABULARIES[id(index)] = Vocabulary(Path(db), schema, index)
    return known


def metric_id(name: str) -> str:
    return f"{METRIC}:{name}"


def value_id(column: str, value: str) -> str:
    return f"{VALUE}:{column}={value}"


def split_value(target: str) -> tuple[str, str]:
    """``value:DimProduct.Color=Red`` → ("DimProduct.Color", "Red"); ("", "") for a metric."""
    if not target.startswith(f"{VALUE}:"):
        return "", ""
    column, _, value = target.removeprefix(f"{VALUE}:").partition("=")
    return column, value


def _candidate_phrases(target: str, vocabulary: Vocabulary) -> list[str]:
    """Ways to say the target, the clearest first; none when it does not exist."""
    column, value = split_value(target)
    if column:
        return [value] if value in vocabulary.index.values.get(column, []) else []
    if target not in vocabulary.schema:
        return []
    metric = vocabulary.schema.nodes[target]
    label = re.sub(r"\(.*?\)", "", metric["label"]).strip().lower()
    return [label, metric["name"].replace("_", " "), *metric["synonyms"]]


def phrase(target: str, vocabulary: Vocabulary) -> str | None:
    """Words that mean exactly this target, or None when there are none."""
    for candidate in _candidate_phrases(target, vocabulary):
        found = memory.resolve_target(candidate, vocabulary.schema, vocabulary.index)
        if found is not None and _id_of(found) == target:
            return candidate
    return None


def _id_of(found: dict[str, Any]) -> str:
    if found["kind"] == METRIC:
        return metric_id(found["metric"])
    return value_id(found["column"], found["text"])


def meaning_of(text: str, vocabulary: Vocabulary) -> str | None:
    """The one target these words mean today, or None."""
    found = memory.resolve_target(text, vocabulary.schema, vocabulary.index)
    return _id_of(found) if found is not None else None


def label(target: str, vocabulary: Vocabulary) -> str:
    """The target in words a person knows: "Reseller sales (USD)", "Helmets (product subcategory)"."""
    column, value = split_value(target)
    if column:
        return f"{value} ({vocabulary.index.label(column)})"
    return str(vocabulary.schema.nodes[target]["label"])


def countries_in(question: str, vocabulary: Vocabulary, country_column: str) -> list[str]:
    """The countries a question is about, in its order. "Northwest" counts as the United States."""
    if country_column not in vocabulary.index.values:
        return []
    known = set(vocabulary.index.values[country_column])
    places = understood.safe_hierarchy(vocabulary.db, vocabulary.index)
    found: list[str] = []
    for match in vocabulary.index.match(question):
        country = match.value if match.value in known and _is_place(match, country_column) else None
        if country is None and places is not None:
            above = dict(places.chain(match.column, match.value))
            country = above.get(country_column)
        if country is not None and country not in found:
            found.append(country)
    return found


def _is_place(match: Any, country_column: str) -> bool:
    """"France" is found as a sales region first; the country is among its other readings."""
    return match.column == country_column or any(country_column in other for other in match.alternatives)
