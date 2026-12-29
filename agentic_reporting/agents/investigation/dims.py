"""The cut catalogue (``specs/investigate.yaml``) and the scope of an investigation. No model.

    s = scope("samples/adventureworks.sqlite", "total_sales")
    allowed(s, db)     # ['channel', 'product_category', ..., 'colour']

A cut is offered only if its column is reachable from the metric's table along the governed
joins, many side to one side (``reader.reachable``: the fan-trap rule every SQL path keeps),
and only if the scope does not already fix it to one value, directly or through a roll-up
(a filter on Mountain Bikes fixes the category to Bikes).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting.agents.investigation.plan import Aggregation, Scope, ScopeFilter
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, ROOT

DEFAULT_CUTS = ROOT / "specs" / "investigate.yaml"
_DISTINCT_RE = re.compile(r"\bCOUNT\s*\(\s*DISTINCT\b", re.I)


@dataclass(frozen=True)
class Dimension:
    name: str
    label: str
    column: str                     # table.column


def catalogue(path: str | Path = DEFAULT_CUTS) -> list[Dimension]:
    """Every cut in the file, in file order."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = [Dimension(c["name"], c["label"], c["column"]) for c in data.get("cuts", [])]
    names = [d.name for d in out]
    if dupes := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"duplicate cut names: {dupes}")
    return out


def by_name(name: str, path: str | Path = DEFAULT_CUTS) -> Dimension:
    for d in catalogue(path):
        if d.name == name:
            return d
    raise KeyError(f"unknown cut {name!r}")


def aggregation(mdef: dict[str, Any]) -> Aggregation:
    """From the governed definition: a percent unit is a ratio, COUNT(DISTINCT) a distinct
    count, anything else a sum."""
    if mdef.get("unit") == "pct":
        return "ratio"
    if _DISTINCT_RE.search(mdef.get("expression", "")):
        return "distinct_count"
    return "sum"


def scope(db: str | Path, metric: str, filters: list[ScopeFilter] | None = None,
          metrics_path: str | Path = DEFAULT_METRICS) -> Scope:
    """The scope of ``metric`` in ``db``, its label, unit and aggregation from the spec."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(db, metrics_path)
    node = g.nodes.get(f"metric:{metric}")
    if node is None:
        raise ValueError(f"metric {metric!r} is not governed in this database")
    return Scope(metric=metric, metric_label=node["label"], filters=list(filters or []),
                 unit=node.get("unit"), aggregation=aggregation(node))


def filters_in(question: str, db: str | Path,
               metrics_path: str | Path = DEFAULT_METRICS) -> list[ScopeFilter]:
    """The names a question gives (value index), as resolved filters, the product's way."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.data.values import filters_from
    _, idx = knowledge(db, metrics_path)
    return [ScopeFilter(**f) for f in filters_from(idx.match(question))]


def fixed_columns(s: Scope, db: str | Path,
                  metrics_path: str | Path = DEFAULT_METRICS) -> set[str]:
    """Columns the scope holds to one value: a one-value filter, and what it rolls up to."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.understood import safe_hierarchy
    _, idx = knowledge(db, metrics_path)
    h = safe_hierarchy(db, idx)
    out: set[str] = set()
    for f in s.filters:
        if len(f.values) != 1:
            continue
        out.add(f.column)
        if h is not None:
            out |= {col for col, _ in h.chain(f.column, f.values[0])}
    return out


def allowed(s: Scope, db: str | Path, *, path: str | Path = DEFAULT_CUTS,
            metrics_path: str | Path = DEFAULT_METRICS) -> list[str]:
    """The cut names this scope may use, in catalogue order."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.reader import reachable
    g, _ = knowledge(db, metrics_path)
    table = g.nodes[f"metric:{s.metric}"]["table"]
    reach = reachable(g, table)
    fixed = fixed_columns(s, db, metrics_path)
    return [d.name for d in catalogue(path)
            if f"column:{d.column}" in g and d.column.split(".", 1)[0] in reach
            and d.column not in fixed]
