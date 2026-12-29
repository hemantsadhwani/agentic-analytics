"""Which agents can run for this question. Code decides, from the scope and what is set up here."""

from __future__ import annotations

from agentic_reporting.agents.investigation.run import Run

# Relationships questions code can write: the cut of a name -> what belongs to it.
RELATIONS = {
    "product_category": "Which product subcategories are in the {m} category?",
    "product_subcategory": "Which product models are in the {m} subcategory?",
    "sales_territory_group": "Which sales territory countries are in the {m} territory group?",
    "sales_territory_country": "Which sales territory regions are in {m}?",
}


def availability(run: Run, round_: int = 1) -> dict[str, str]:
    """Per agent: "available" or "not available: <why>". Code decides, from the scope."""
    from agentic_reporting.agents.investigation.forecast_evidence import months_of, series_for
    out = {"sales": "available"}
    table = _table(run)
    if run.forecasts is None:
        out["forecast"] = "not available: no forecast store is set up here"
    elif round_ > 1:
        out["forecast"] = "not available: the forecast check runs in round 1 only"
    else:
        args, _, why = series_for(run.scope, table)
        if args is None:
            out["forecast"] = f"not available: {why}"
        elif months_of(run.periods.b) is None:
            out["forecast"] = "not available: the later period is not whole calendar months"
        else:
            out["forecast"] = "available"
    out["documents"] = "available" if run.docs is not None else \
        "not available: no documents are set up here"
    if run.graph is None:
        out["relationships"] = "not available: no knowledge graph is set up here"
    elif round_ == 1 and not _relation_target(run):
        out["relationships"] = ("not available in round 1: the question names nothing to look "
                                "up; it can run in round 2 on the biggest mover")
    else:
        out["relationships"] = "available"
    return out


def _table(run: Run) -> str:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(run.db)
    return g.nodes[f"metric:{run.scope.metric}"]["table"]


def _relation_target(run: Run) -> tuple[str, str] | None:
    """(name, cut) of a filter in the scope that the knowledge graph can expand."""
    from agentic_reporting.agents.investigation.dims import catalogue
    by_col = {d.column: d.name for d in catalogue()}
    for f in run.scope.filters:
        cut = by_col.get(f.column)
        if cut in RELATIONS and len(f.values) == 1:
            return f.values[0], cut
    return None
