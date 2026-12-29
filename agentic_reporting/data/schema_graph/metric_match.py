"""Link, step 1: which governed metric the question names, or a question back when a word has two meanings."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import networkx as nx

from agentic_reporting.data.schema_graph.words import GENERIC, TABLE_PREFIXES, in_order, is_key, tokens


def _words_outside_schema_names(q: list[str], g: nx.DiGraph, metric_nodes: list[str]) -> list[str]:
    """The question's word stems that are not inside a table or column name written out in
    the question ("sales territory region", "order quantity"): those words name a column, so
    they are a weak reason to pick a metric. A name whose words are exactly a metric's own
    phrase ("reseller sales" is a table and a metric) claims nothing: the metric keeps it.
    Only names of two or more words count; one word alone ("sales") stays a metric word."""
    metric_phrases = {frozenset(tokens(p)) for n in metric_nodes
                      for p in [g.nodes[n]["name"].replace("_", " "), *g.nodes[n]["synonyms"]]}
    names: list[list[str]] = []
    for _, d in g.nodes(data=True):
        if d["kind"] == "table":
            names.append([t for t in tokens(d["name"]) if t not in TABLE_PREFIXES])
        elif d["kind"] == "column" and not is_key(d["name"]):
            names.append([t for t in tokens(d["name"]) if t not in GENERIC])
    for dim in g.graph.get("dimensions", []):
        names += [tokens(p) for p in [dim["label"], *dim["synonyms"]]]
    claimed: set[int] = set()
    for name in names:
        n = len(name)
        if n < 2 or frozenset(name) in metric_phrases:
            continue
        for i in range(len(q) - n + 1):
            if q[i:i + n] == name:
                claimed.update(range(i, i + n))
    return [w for i, w in enumerate(q) if i not in claimed]


@dataclass
class MetricMatch:
    """A governed metric whose name or synonym appears in the question, word by word in order."""
    is_own_phrase: bool     # needs no word that sits inside a table or column name in the question
    word_count: int
    yaml_order: int
    name: str
    phrase: str

    @property
    def score(self) -> tuple[bool, int]:
        """How well the phrase matched; two metrics with equal scores are a tie."""
        return (self.is_own_phrase, self.word_count)

    @property
    def rank(self) -> tuple[bool, int, int]:
        """The score, then earlier in the metrics file: the highest rank is picked."""
        return (self.is_own_phrase, self.word_count, -self.yaml_order)


@dataclass
class MetricReading:
    """What the question says about its metric: the one picked (or none), the metrics that tied
    with it, a question back for an ambiguous word, and the question words this explained."""
    name: str | None = None
    phrase: str = ""
    chosen_by_user: bool = False
    ties: list[str] = field(default_factory=list)
    clarify: dict[str, Any] | None = None
    words: set[str] = field(default_factory=set)

    @property
    def metric_words(self) -> set[str]:
        """The word stems of the matched phrase; none when the user chose the metric."""
        if self.name is None or self.chosen_by_user:
            return set()
        return set(tokens(self.phrase))


def _metric_matches(q: list[str], g: nx.DiGraph) -> list[MetricMatch]:
    """Every metric name or synonym whose word stems are in the question, in the same order."""
    metric_nodes = [n for n, d in g.nodes(data=True) if d["kind"] == "metric"]
    free = _words_outside_schema_names(q, g, metric_nodes)
    matches = []
    for order, node in enumerate(metric_nodes):
        data = g.nodes[node]
        for phrase in [data["name"].replace("_", " "), *data["synonyms"]]:
            phrase_words = tokens(phrase)
            if in_order(phrase_words, q):
                matches.append(MetricMatch(in_order(phrase_words, free), len(set(phrase_words)),
                                           order, data["name"], phrase))
    return matches


def _metric_ties(matches: list[MetricMatch], best: MetricMatch) -> list[str]:
    """The other metrics whose best phrase scored exactly as well as the one picked."""
    scores: dict[str, tuple[bool, int]] = {}
    for match in matches:
        scores[match.name] = max(scores.get(match.name, (False, 0)), match.score)
    return [name for name, score in scores.items() if score == best.score and name != best.name]


def _words_of_phrases_for(metric: str, ambiguous: list[dict[str, Any]]) -> set[str]:
    """Every word in the phrases of the ambiguous groups that offer this metric."""
    words: set[str] = set()
    for group in ambiguous:
        if metric in group["options"]:
            for phrase in group["phrases"]:
                words.update(tokens(phrase))
    return words


def _first_phrase_inside(phrases: list[str], question_words: set[str]) -> str | None:
    """The first phrase whose words all appear in the question."""
    for phrase in phrases:
        phrase_words = set(tokens(phrase))
        if phrase_words and phrase_words <= question_words:
            return phrase
    return None


def _clarify(g: nx.DiGraph, question_words: set[str]) -> dict[str, Any] | None:
    """The first ambiguous word in the question, as a question back with its metric options."""
    for group in g.graph.get("ambiguous", []):
        hit = _first_phrase_inside(group["phrases"], question_words)
        if hit:
            options = [{"metric": option, "label": g.nodes[f"metric:{option}"]["label"]}
                       for option in group["options"]]
            return {"ask": group["ask"], "phrase": hit, "options": options}
    return None


def _read_metric(q: list[str], g: nx.DiGraph, metric: str | None) -> MetricReading:
    """The metric the question names (the best match), the user's choice, or a question back."""
    qset = set(q)
    matches = _metric_matches(q, g)
    reading = MetricReading()
    for match in matches:
        reading.words |= set(tokens(match.phrase))
    best = max(matches, key=lambda match: match.rank) if matches else None
    if metric is not None:
        if f"metric:{metric}" not in g:
            raise ValueError(f"unknown metric {metric!r} for this database")
        reading.words |= _words_of_phrases_for(metric, g.graph.get("ambiguous", [])) & qset
        reading.name = metric
        reading.phrase = "chosen by the user"
        reading.chosen_by_user = True
    elif best is not None:
        reading.name = best.name
        reading.phrase = best.phrase
        reading.ties = _metric_ties(matches, best)
    else:
        reading.clarify = _clarify(g, qset)
        if reading.clarify:
            reading.words |= set(tokens(reading.clarify["phrase"]))
    return reading
