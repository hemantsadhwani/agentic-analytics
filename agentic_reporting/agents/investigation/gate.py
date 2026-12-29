"""Is this question an investigation, and what exactly is investigated? Code only, no model.

    g = decide(question, db, Reading(graph, idx, lr), metric=None)
    g.kind      # "no" (today's route) | "ask" (a clarify or refused answer) | "investigate"

**Yes** needs a why-phrase ("why", "what caused", "what drove", "what explains", "reason for",
"how come") and a governed metric. A forecast question ("why is the forecast so low?") keeps
the forecast route: ``chat`` sends it there before this gate is ever asked.

**The scope** comes from the product's own resolvers: the metric from ``link`` (with the
user's clarify choice when there is one), the filters from the value index
(``values.filters_from``), the two periods from ``periods.resolve``. One trap is fixed here and
only here: "total units by sales territory region" ties "total units" with "total sales"
(the word "sales" sits inside the dimension's name) and file order picks total sales. The gate
reads the metric again with the dimension phrases taken out of the question; a tie that is
left is asked back. The old route keeps its behaviour.

**Not answered as asked** (the product's normal ``clarify`` / ``refused`` answers, with options):

* a target, quota, plan or budget ("why did we miss target?"): the data holds no targets;
* two metrics still tied ("margin" never gets here: ``link`` already asks "dollars or percent?");
* no period, or a period named two ways (``periods.AskBack``);
* a period with no data at all.

A word the gate cannot place (not a why-word, a change word, a period word, a name or the
metric) returns "no": today's route then answers "I could not match ...", so a dropped word
never becomes a dropped filter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

from agentic_reporting.agents.investigation.plan import AskBack, PeriodPair, Scope
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, link, tokens

WHY_RE = re.compile(r"\b(?:why|how\s+come|reasons?\s+(?:for|behind)|what\s+(?:caused|causes|"
                    r"drove|drives|explains|explained|is\s+behind|was\s+behind|led\s+to))\b",
                    re.I)
TARGET_RE = re.compile(r"\b(?:targets?|quotas?|goals?|budget(?:ed|s)?|plan(?:ned)?|"
                       r"miss(?:ed|ing)?)\b", re.I)
# Words a "why did it change" question may hold besides names, the metric and time words.
VOCAB = frozenset(tokens(
    "why how come reason reasons behind cause caused causes drove drive drives driven explain "
    "explains explained led lead change changed changes changing fall fell fallen falling drop "
    "dropped dropping drops jump jumped jumping jumps rise rose risen rising rises increase "
    "increased increasing decrease decreased decreasing decline declined declining grow grew "
    "grown growing growth spike spiked dip dipped slump slumped surge surged soar soared "
    "plunge plunged collapse collapsed shrink shrank shrunk up down so sharply suddenly "
    "happen happened higher lower big large small strong weak much more less sale"))


@dataclass
class Gate:
    """The gate's verdict. ``answer`` is set for ``ask``; ``scope`` and ``periods`` for
    ``investigate``. ``understood``: how the question was read, one plain line each."""
    kind: Literal["no", "ask", "investigate"]
    answer: Any = None                         # chat.ChatAnswer for "ask"
    scope: Scope | None = None
    periods: PeriodPair | None = None
    understood: list[str] = field(default_factory=list)
    named_cuts: list[str] = field(default_factory=list)   # cuts the question names ("by region")
    reason: str = ""


def is_why(question: str) -> bool:
    return bool(WHY_RE.search(question))


def _metric_label(g: Any, name: str) -> str:
    return g.nodes[f"metric:{name}"]["label"]


def _dimension_phrases(g: Any) -> list[str]:
    """The names of the cuts and of the governed dimensions: a metric word inside one of them
    ("sales" in "sales territory region") is not the metric."""
    from agentic_reporting.agents.investigation.dims import catalogue
    out = {d.label for d in catalogue()}
    for d in g.graph.get("dimensions", []):
        out |= {d["label"], *d.get("synonyms", [])}
    return sorted(out, key=len, reverse=True)


def pick_metric(question: str, g: Any, lr: Any) -> tuple[str | None, list[str], str]:
    """(metric, still tied, how it was picked). Ties are read again with the dimension
    phrases taken out of the question."""
    first = lr.metrics[0]
    if not lr.metric_ties:
        return first, [], ""
    q = question
    for p in _dimension_phrases(g):
        q = re.sub(rf"(?i)\b{re.escape(p)}\b", " ", q)
    again = link(q, g)
    if again.metrics and not again.metric_ties:
        return again.metrics[0], [], (
            f"metric read as {_metric_label(g, again.metrics[0])}: the word that also names "
            f"{_metric_label(g, first)} is part of a dimension's name")
    return None, sorted({first, *lr.metric_ties}), ""


def _latest_month(anchor: date) -> str:
    """The month of the data's last complete date, as "November 2013" (the month the
    product's monthly review reports on)."""
    return anchor.strftime("%B %Y")


def _rephrase(question: str, period: str) -> str:
    """The question with its period words replaced by ``period`` ("in November 2013")."""
    q = question.strip().rstrip("?")
    return f"{q} in {period}?"


def _data_range(db: str | Path, metric: str, g: Any) -> tuple[date | None, date | None]:
    from agentic_reporting.agents.investigation.completeness import first_dates
    from agentic_reporting.agents.sales_chat.chat import last_dates
    col = g.nodes[f"metric:{metric}"].get("time_column")
    if not col:
        return None, None
    first, last = first_dates(db, col, g), last_dates(db, col, g)
    return (min(first.values()) if first else None), (max(last.values()) if last else None)


def _ask(status: str, question: str, text: str, options: list[dict[str, str]],
         reason: str) -> Gate:
    from agentic_reporting.agents.sales_chat.chat import ChatAnswer
    return Gate("ask", answer=ChatAnswer(status, question, text, options=options),  # type: ignore[arg-type]
                reason=reason)


@dataclass(frozen=True)
class Reading:
    """How the chat read the question before the gate: the schema graph, the value index and
    ``link``'s reading (``chat/routing.py`` made all three)."""
    graph: Any
    values: Any
    linked: Any


def decide(question: str, db: str | Path, reading: Reading, *,
           metric: str | None = None, metrics_path: str | Path = DEFAULT_METRICS) -> Gate:
    """The gate. ``reading`` is the chat's reading of the question; ``metric`` is the user's
    answer to a clarifying question, if any."""
    g, idx, lr = reading.graph, reading.values, reading.linked
    from agentic_reporting.agents.investigation import dims, periods
    from agentic_reporting.agents.sales_chat.chat import time_words, without_spans
    from agentic_reporting.agents.sales_chat.forecast_chat import is_forecast_question
    if not is_why(question) or is_forecast_question(question):
        return Gate("no", reason="not a why question")
    name = metric or (lr.metrics[0] if lr.metrics else None)
    anchor = periods.anchor_of(db, name or "total_sales", metrics_path)
    example = _latest_month(anchor) if anchor else "a named month"
    if TARGET_RE.search(question):
        label = _metric_label(g, name).split(" (")[0].lower() if name else "total sales"
        return _ask("refused", question,
                    "This data holds no targets, quotas or plans, so I cannot say why one was "
                    "missed. I can explain why a number changed between two periods.",
                    [{"label": f"why {label} changed in {example}",
                      "rephrase": f"Why did {label} change in {example}?"}], "target")
    if name is None:
        return Gate("no", reason="no governed metric")
    note = ""
    if metric is None:
        name, tied, note = pick_metric(question, g, lr)
        if name is None:
            return _ask("clarify", question, "Which number should I explain?",
                        [{"label": _metric_label(g, m), "metric": m} for m in tied], "metric tie")
    matches = idx.match(question)
    rest = without_spans(question, [(m.start, m.end) for m in matches])
    known = VOCAB | time_words(periods.expand(rest))
    leftover = [w for w in lr.unexplained if w not in known]
    if leftover:
        return Gate("no", reason=f"words not understood: {leftover}")
    pp = periods.resolve(question, db, name, metrics_path=metrics_path)
    if isinstance(pp, AskBack):
        opts = ([{"label": o["label"], "rephrase": re.sub(r"(?i)\band\s+(?:the\s+)?last\s+year\b",
                                                          o["rephrase"], question, count=1)}
                 for o in pp.options] if pp.options else
                [{"label": f"in {example}", "rephrase": _rephrase(question, example)}])
        return _ask("clarify", question, pp.text, opts, pp.reason)
    first, last = _data_range(db, name, g)
    if first and last and (pp.b.start > last.isoformat() or pp.b.end < first.isoformat()):
        return _ask("refused", question,
                    f"The data for {_metric_label(g, name)} runs from {first} to {last}; "
                    f"{pp.b.label} has no data, so there is nothing to explain.",
                    [{"label": f"in {example}", "rephrase": _rephrase(
                        re.sub(r"(?i)\s+(?:in|during)\s+.*$", "", question), example)}],
                    "out of range")
    filters = dims.filters_in(question, db, metrics_path)
    s = dims.scope(db, name, filters, metrics_path)
    named = [c.name for c in dims.catalogue()
             if any(d.get("column") == c.column for d in lr.dimensions)
             or re.search(rf"(?i)\bby\s+{re.escape(c.label)}\b", question)]
    understood = [f"{s.metric_label}: the governed metric {s.metric}"
                  + (" (your choice)" if metric else "")]
    if note:
        understood.append(note)
    understood += [f"{f.label} = {', '.join(f.values)}" for f in s.filters]
    understood.append(pp.understood)
    return Gate("investigate", scope=s, periods=pp, understood=understood, named_cuts=named)
