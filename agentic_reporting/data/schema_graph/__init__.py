"""The schema graph: a map of the warehouse for schema linking. The rows stay in the warehouse.

    g = build_schema_graph("samples/sales.sqlite")          # tables, columns, joins, metrics
    r = link("Which region had the highest net revenue last month?", g)
    r.tables, r.join_path, r.metrics, r.confidence

**Build** reads only SQLite metadata (``sqlite_master``, ``PRAGMA table_info``,
``PRAGMA foreign_key_list``) over the read-only connection. It never reads a data row.
Nodes (``kind``):

* ``table:<t>`` and ``column:<t>.<c>`` (type, primary key). A SQL view is a table node too
  (``view=True``): ``FactSales`` is internet and reseller sales in one shape;
* ``join:<t>.<c>=<t2>.<c2>``: a join key, from a foreign key, from a ``datasets:`` entry in
  the metrics file (a view has no foreign keys, so its joins are declared there), or
  inferred when two tables share a ``*_id`` column that is the primary key of one of them.
  The left side holds the key (many rows), the right side is the table it points to (one row);
* ``metric:<name>``: a governed metric from ``specs/metrics.yaml`` (expression, grain,
  time column, owner), loaded only if its table and columns exist in this database;
* ``term:<phrase>``: a metric synonym.

Edges (``kind``): ``has_column`` (table → column), ``joins_on`` (join → both columns),
``derives_from`` (metric → column or metric), ``synonym_of`` (term → metric).

**Link** is deterministic and has no LLM and no embeddings. Candidates come from lexical
overlap between the question and table names, column names, metric names and synonyms
(lower-cased, CamelCase and ``_`` split, plural ``s`` stripped). A metric phrase matches when
its words appear in the question in the same order ("reseller sales" matches "reseller
sales in 2013", not "total sales by reseller"); the longest phrase wins, so "internet sales"
beats the company total "sales". The best-scoring metric is
expanded along ``derives_from``. Every candidate table is then connected to the anchor table
(the metric's table) by the shortest path that follows joins **from the many side to the one
side only** (fact → dimension → parent dimension). A path that would go back from a
dimension to another fact table would repeat rows and inflate the sum (a fan trap), so that
table is reported ``unreachable`` instead. ``confidence`` is a documented heuristic, not a
probability.

A word that names several governed metrics (a bare "margin": dollars or percent of sales?)
is listed under ``ambiguous:`` in the metrics file; if no specific metric matched, ``link``
returns ``clarify`` with the options instead of guessing.
"""

from agentic_reporting.data.schema_graph.build import (
    DEFAULT_GRAPH_OUT,
    build_schema_graph,
    summary,
    to_json,
    write_json,
)
from agentic_reporting.data.schema_graph.link_result import LinkResult, format_link
from agentic_reporting.data.schema_graph.linker import link
from agentic_reporting.data.schema_graph.metrics_file import (
    DEFAULT_METRICS,
    ROOT,
    Dataset,
    Dimension,
    Metric,
    load_ambiguous,
    load_datasets,
    load_dimensions,
    load_metrics,
)
from agentic_reporting.data.schema_graph.words import (
    GENERIC,
    STOP,
    TABLE_PREFIXES,
    TIME_WORDS,
    is_key,
    split_camel,
    stem,
    tokens,
)

__all__ = [
    "DEFAULT_GRAPH_OUT", "DEFAULT_METRICS", "Dataset", "Dimension", "GENERIC", "LinkResult", "Metric",
    "ROOT", "STOP", "TABLE_PREFIXES", "TIME_WORDS", "build_schema_graph", "format_link", "is_key",
    "link", "load_ambiguous", "load_datasets", "load_dimensions", "load_metrics", "split_camel", "stem",
    "summary", "to_json", "tokens", "write_json",
]
