"""The label is the KPI: an example is kept only if code agrees with its label.

The checks use the product's own code where it exists, so a label can never teach the model
something the product would read differently:

* names: the metric is governed; every column is an entity column REACHABLE from the metric's
  table (foreign keys / declared joins);
* filters: the phrase is in the question and is a value of that column in the warehouse;
* time: ``timeframe.resolve`` finds exactly the labelled phrase (or nothing, if none is
  labelled); with a comparison, ``timeframe.resolve_two`` finds the labelled relation and
  primary phrase; without one it finds no second period;
* grain: ``timeframe.time_grain`` finds exactly the labelled grain (or none);
* ranking: N is written in the question, as a digit or a word.

``check`` returns None when the example passes, else the reason it is dropped.
"""

from __future__ import annotations

import re

from agentic_reporting.agents.sales_chat.timeframe import resolve, resolve_two, time_grain
from finetuning.reader import config
from finetuning.reader.families import RANK_WORDS
from finetuning.reader.schema import ReadRequest
from finetuning.reader.vocab import Vocab


def _name_problem(req: ReadRequest, vocab: Vocab) -> str | None:
    """The metric is governed; every column is an entity column, used once, reachable."""
    if req.metric is not None and req.metric not in vocab.metrics:
        return "metric is not governed"
    cols = list(req.group_by) + [f.column for f in req.filters]
    if any(c not in vocab.columns for c in cols):
        return "column is not an entity column"
    if len(set(cols)) != len(cols):
        return "a column is used twice"
    if req.metric:
        reach = vocab.reachable[vocab.metrics[req.metric].table]
        if any(vocab.columns[c].table not in reach for c in cols):
            return "column not reachable from the metric"
    return None


def _filter_problem(q: str, req: ReadRequest, vocab: Vocab) -> str | None:
    """Every filter phrase is in the question and is a value of its column."""
    for f in req.filters:
        if f.phrase not in q:
            return "filter phrase not in the question"
        if f.phrase not in vocab.all_values[f.column]:
            return "filter phrase is not a value of its column"
    return None


def _time_problem(question: str, q: str, req: ReadRequest) -> str | None:
    """``timeframe.resolve`` / ``resolve_two`` find exactly the labelled time and comparison."""
    one = resolve(question, config.ANCHOR)
    two = resolve_two(question, config.ANCHOR)
    if req.compare:
        if two is None or two.relation != req.compare:
            return "comparison not resolved as labelled"
        if two.primary.phrase != req.time:
            return "comparison's first period differs from the label"
    else:
        if two is not None:
            return "a second period is in the question but not labelled"
        if (one.phrase if one else None) != req.time:
            return "time phrase differs from timeframe.resolve"
    if req.time and req.time not in q:
        return "time phrase not in the question"
    return None


def _grain_problem(question: str, req: ReadRequest) -> str | None:
    """``timeframe.time_grain`` finds exactly the labelled grain (or none)."""
    g = time_grain(question)
    if (g.unit if g else None) != req.grain:
        return "grain differs from timeframe.time_grain"
    return None


def _rank_problem(q: str, req: ReadRequest) -> str | None:
    """A ranking's N is written in the question, as a digit or a word."""
    if req.rank:
        words = set(re.findall(r"[a-z]+|\d+", q))
        if str(req.rank.n) not in words and RANK_WORDS.get(req.rank.n) not in words:
            return "rank size not in the question"
    return None


def check(question: str, req: ReadRequest, vocab: Vocab) -> str | None:
    q = question.lower()
    if req.status == "refuse":
        return None
    return (_name_problem(req, vocab) or _filter_problem(q, req, vocab)
            or _time_problem(question, q, req) or _grain_problem(question, req)
            or _rank_problem(q, req))
