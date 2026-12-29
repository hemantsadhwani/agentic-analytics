"""The four specialist agents. Each runs one task and returns typed findings.

    result = execute(run, task)       # on a worker thread, inside progress.task(...)

* **Sales analyst** (a model decision, code numbers). Round 1's minimum (``planner.
  round1_minimum``) is a sales task of its own with preset cuts: the standard splits, run by
  code with no model call. In the other tasks the model picks up to 3 cuts from the typed list
  this scope allows (``dims.allowed``: an enum in the tool schema), told which ones code
  already measures (a repeat is skipped); code checks the picks and runs each cut
  (``cuts.run_cut``: SQL compiled by code for each period, never written by a model). Then the
  model may pick up to 2 drill-downs (a cut inside one top member of ANY round-1 cut, the
  standard splits included: the task waits briefly for the minimum's task); code checks and
  runs them. One repair per pick with the problems quoted; then nothing is added (the
  standard splits stand) and no drill-down. Lines are written by code.
* **Forecast check** (tool only, no model). See ``forecast``.
* **Documents** (the governed documents route). Code finds the eligible promotions and data
  notes (dates and channel checked against the warehouse rows), ``DocIndex.retrieve`` ranks
  them for a code-built query, ``rag.answer_from_documents`` has the model cite the ones that
  answer it (its own number check applies). Cited passages only. Nothing found is a finding
  with status ``nothing``, not a failure.
* **Relationships** (the graph route). A code-built question ("which product models are in
  the Touring Bikes subcategory?") through ``graph_chat.graph_answer``: text-to-Cypher under its
  guard, the answer a template over the rows. Skipped when no knowledge graph is set up.

Stages reported (``progress.stage``): ``pick_cuts``, ``run_cut``, ``pick_drills`` (sales);
``call_tool`` (forecast); ``retrieve``, then ``write_answer`` / ``check`` inside the documents
route; ``write_cypher`` / ``run_cypher`` / ``write_answer`` inside the graph route. A cut's
queries (and the forecast check's actuals) are compiled by code, so they run under
``progress.reporting(None)``: one ``run_cut`` (or ``call_tool``) stage, no inner ``write_sql`` /
``run_sql`` stages that would read as a model writing SQL.
"""

from agentic_reporting.agents.investigation.agents.cut_report import SHOWN, cut_finding
from agentic_reporting.agents.investigation.agents.document_search import documents
from agentic_reporting.agents.investigation.agents.promotions import (
    DOC_SOURCES,
    eligible,
    promotion_counts,
    promotion_rows,
    scope_channel,
)
from agentic_reporting.agents.investigation.agents.relations import relationships
from agentic_reporting.agents.investigation.agents.run_task import execute
from agentic_reporting.agents.investigation.agents.sales_analyst import cut_key

__all__ = [
    "DOC_SOURCES", "SHOWN", "cut_finding", "cut_key", "documents", "eligible", "execute",
    "promotion_counts", "promotion_rows", "relationships", "scope_channel",
]
