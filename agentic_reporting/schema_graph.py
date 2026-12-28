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

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import networkx as nx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentic_reporting.data import connect_ro
from agentic_reporting.spec import FORBIDDEN

ROOT = Path(__file__).resolve().parent.parent
# The repo's specs/ in a checkout or editable install; ./specs/ when installed elsewhere (Docker).
DEFAULT_METRICS = next((p for p in (ROOT / "specs" / "metrics.yaml", Path("specs") / "metrics.yaml")
                        if p.is_file()), ROOT / "specs" / "metrics.yaml")
DEFAULT_GRAPH_OUT = Path(".agentic_reporting") / "schema_graph.json"

# Words that carry no schema meaning. Kept short and explicit so linking stays explainable.
STOP = frozenset([
    "a", "an", "the", "of", "in", "on", "for", "to", "by", "per", "and", "or", "with", "from", "at",
    "as", "is", "are", "was", "were", "be", "been", "did", "do", "does", "had", "has", "have",
    "what", "which", "who", "whom", "how", "many", "much", "we", "our", "us", "me", "show", "list",
    "give", "get", "got", "tell", "most", "highest", "lowest", "top", "least", "best", "worst",
    "largest", "smallest", "biggest", "earned", "made", "each", "all", "any", "there", "their",
    "it", "its", "than", "that", "were", "did", "can", "could", "would", "please", "about",
    "across", "include", "included", "includes", "including", "contain", "contains", "containing",
    "during", "between", "versus", "vs", "compare", "compared", "breakdown", "split", "overall",
    "total", "we", "go", "went", "look", "see",
])
# Time words: not linked to a node, but they count as understood (the SQL writer handles
# "last month" with the metric's time column).
TIME_WORDS = frozenset([
    "last", "latest", "previous", "prior", "current", "this", "month", "monthly", "week", "weekly",
    "year", "yearly", "quarter", "day", "daily", "today", "yesterday",
])
# Column-name parts too generic to link on by themselves.
GENERIC = frozenset({"id", "name", "at", "to", "of", "the", "is", "pct", "key", "english",
                     "alternate"})
# Star-schema prefixes: ``DimProduct`` is the product table, ``FactInternetSales`` internet sales.
TABLE_PREFIXES = frozenset({"dim", "fact"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_FORBIDDEN_RE = re.compile(r"\b(" + "|".join(FORBIDDEN) + r")\b", re.IGNORECASE)

# confidence = W_METRIC·[metric found] + W_JOINED·[every candidate table joined]
#            + W_COVERAGE·(share of content words explained by a node or a time word)
W_METRIC, W_JOINED, W_COVERAGE = 0.4, 0.3, 0.3
PATH_EDGES = frozenset({"has_column", "joins_on"})


# --- tokens ------------------------------------------------------------------------------

def stem(word: str) -> str:
    """Crude singular: ``categories``→``category``, ``orders``→``order``, ``sales``→``sale``."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def split_camel(text: str) -> str:
    """``EnglishProductName`` → ``English Product Name``; ``order_date`` is unchanged."""
    return _CAMEL_RE.sub(" ", text)


def tokens(text: str) -> list[str]:
    """Lower-case word stems, stop words removed (``_``, ``-`` and CamelCase split). ``%`` is
    the word "percent": dropping it read "gross margin %" as the dollar metric (10 Dec 2026)."""
    text = split_camel(text).lower().replace("_", " ").replace("%", " percent ")
    return [stem(w) for w in _TOKEN_RE.findall(text) if w not in STOP]


def is_key(column: str) -> bool:
    """A surrogate or foreign key (``customer_id``, ``ProductKey``): linked only through joins."""
    return column == "id" or column.endswith("_id") or column.endswith("Key")


def is_label(column: str) -> bool:
    return column.endswith("_name") or (column.endswith("Name") and not is_key(column))


# --- governed metrics --------------------------------------------------------------------

class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    table: str
    expression: str
    grain: str
    time_column: str | None = None
    derives_from: list[str] = Field(min_length=1)
    synonyms: list[str] = Field(default_factory=list)
    owner: str
    unit: Literal["usd", "count", "pct"] | None = None
    description: str

    @field_validator("expression")
    @classmethod
    def _expression(cls, v: str) -> str:
        if bad := _FORBIDDEN_RE.search(v):
            raise ValueError(f"forbidden keyword {bad.group(1).upper()} in metric expression")
        if ";" in v or "--" in v:
            raise ValueError("metric expression must be one expression, no ';' or comments")
        return v.strip()


class Ambiguous(BaseModel):
    """A word that names several governed metrics; the bot asks which one is meant."""
    model_config = ConfigDict(extra="forbid")

    phrases: list[str] = Field(min_length=1)
    options: list[str] = Field(min_length=2)
    ask: str


class Dimension(BaseModel):
    """A word a question groups or slices by, and the ONE column it means. A bare
    "category" is the product category, never the promotion category: a governed default,
    decided in review, shown to the user as "Understood as" (source: governed dimension)."""
    model_config = ConfigDict(extra="forbid")

    column: str                                   # table.column
    label: str
    synonyms: list[str] = Field(min_length=1)

    @field_validator("column")
    @classmethod
    def _column(cls, v: str) -> str:
        if "." not in v:
            raise ValueError(f"a dimension column must be table.column: {v!r}")
        return v


class Dataset(BaseModel):
    """A view that joins tables into one shape. A view has no foreign keys: joins are declared."""
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    joins: list[tuple[str, str]] = Field(default_factory=list)   # [view.col, dim.key]
    complete_by: str | None = None    # a column of the view: each value has its own last date

    @field_validator("joins")
    @classmethod
    def _joins(cls, v: list[tuple[str, str]]) -> list[tuple[str, str]]:
        for left, right in v:
            if "." not in left or "." not in right:
                raise ValueError(f"a join side must be table.column: {left!r}, {right!r}")
        return v


def load_datasets(path: str | Path = DEFAULT_METRICS) -> list[Dataset]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = [Dataset.model_validate(d) for d in data.get("datasets", [])]
    for d in out:
        if bad := [j[0] for j in d.joins if j[0].split(".", 1)[0] != d.name]:
            raise ValueError(f"dataset {d.name}: a join must start from the dataset, not {bad}")
    return out


def load_ambiguous(path: str | Path = DEFAULT_METRICS) -> list[Ambiguous]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return [Ambiguous.model_validate(a) for a in data.get("ambiguous", [])]


def load_dimensions(path: str | Path = DEFAULT_METRICS) -> list[Dimension]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return [Dimension.model_validate(d) for d in data.get("dimensions", [])]


def load_metrics(path: str | Path = DEFAULT_METRICS) -> list[Metric]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    metrics = [Metric.model_validate(m) for m in data.get("metrics", [])]
    names = [m.name for m in metrics]
    if dupes := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"duplicate metric names: {dupes}")
    return metrics


# --- build -------------------------------------------------------------------------------

def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _join_id(lt: str, lc: str, rt: str, rc: str) -> str:
    return f"join:{lt}.{lc}={rt}.{rc}"


def _add_join(g: nx.DiGraph, step: JoinStep) -> None:
    """A join node between two columns, unless the same join (either way round) is there."""
    jid = _join_id(step.left_table, step.left_column, step.right_table, step.right_column)
    if jid in g or _join_id(step.right_table, step.right_column, step.left_table, step.left_column) in g:
        return
    g.add_node(jid, kind="join", left_table=step.left_table, left_column=step.left_column,
               right_table=step.right_table, right_column=step.right_column, source=step.source)
    g.add_edge(jid, f"column:{step.left_table}.{step.left_column}", kind="joins_on")
    g.add_edge(jid, f"column:{step.right_table}.{step.right_column}", kind="joins_on")


def _add_datasets(g: nx.DiGraph, metrics_path: str | Path) -> None:
    """Declared joins of each dataset whose view is in this database; the rest are skipped."""
    kept = []
    for d in load_datasets(metrics_path):
        if f"table:{d.name}" not in g:
            continue
        if d.complete_by and f"column:{d.name}.{d.complete_by}" not in g:
            raise ValueError(f"dataset {d.name}: complete_by column {d.complete_by} is not in the view")
        for left, right in d.joins:
            if f"column:{left}" in g and f"column:{right}" in g:
                _add_join(g, JoinStep(*left.split(".", 1), *right.split(".", 1), "declared"))
        kept.append(d.model_dump())
    g.graph["datasets"] = kept


@dataclass
class _SqliteSchema:
    """What SQLite's metadata says: the tables and views, their columns, their foreign keys."""
    tables: list[str]
    views: set[str]
    columns: dict[str, list[tuple[str, str, bool]]]       # table -> (name, type, primary key)
    foreign_keys: list[JoinStep]


def _parent_column(parent_column: str | None, parent_columns: list[tuple[str, str, bool]]) -> str | None:
    """The column a foreign key points at: the one it names, else the parent's primary key."""
    if parent_column:
        return parent_column
    return next((name for name, _, is_pk in parent_columns if is_pk), None)


def _read_schema(db_path: str | Path) -> _SqliteSchema:
    """Tables, views, columns and foreign keys from SQLite metadata only (no data row)."""
    conn = connect_ro(db_path)
    try:
        listed = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%' AND name <> '_published' ORDER BY name").fetchall()
        tables = [r[0] for r in listed]
        views = {r[0] for r in listed if r[1] == "view"}
        cols: dict[str, list[tuple[str, str, bool]]] = {}
        raw_fks: list[tuple[str, str, str, str | None]] = []
        for t in tables:
            info = conn.execute(f"PRAGMA table_info({_q(t)})").fetchall()
            cols[t] = [(r[1], (r[2] or "").upper(), bool(r[5])) for r in info]
            # (id, seq, parent table, child column, parent column or NULL = parent's PK, ...)
            raw_fks += [(t, r[3], r[2], r[4])
                        for r in conn.execute(f"PRAGMA foreign_key_list({_q(t)})").fetchall()]
    finally:
        conn.close()
    fks = []
    for t, c, parent, pcol in raw_fks:
        parent_column = _parent_column(pcol, cols.get(parent, []))
        if parent_column:
            fks.append(JoinStep(t, c, parent, parent_column, "foreign_key"))
    return _SqliteSchema(tables, views, cols, fks)


def _add_tables(g: nx.DiGraph, schema: _SqliteSchema) -> None:
    """A node per table (or view) and per column, joined by ``has_column`` edges."""
    for t in schema.tables:
        g.add_node(f"table:{t}", kind="table", name=t, view=t in schema.views)
        for c, ctype, pk in schema.columns[t]:
            g.add_node(f"column:{t}.{c}", kind="column", table=t, name=c, type=ctype, pk=pk)
            g.add_edge(f"table:{t}", f"column:{t}.{c}", kind="has_column")


def _is_primary_key(column: str, table_columns: list[tuple[str, str, bool]]) -> bool:
    """True if ``column`` is a primary-key column of the table these columns belong to."""
    return any(name == column and is_pk for name, _, is_pk in table_columns)


def _add_joins(g: nx.DiGraph, schema: _SqliteSchema) -> None:
    """Joins from foreign keys, then inferred ones: a shared ``*_id`` column that is the
    primary key of exactly one side."""
    for step in schema.foreign_keys:
        if (f"column:{step.left_table}.{step.left_column}" in g
                and f"column:{step.right_table}.{step.right_column}" in g):
            _add_join(g, step)
    for t in schema.tables:
        for c, _, pk in schema.columns[t]:
            if pk or not c.endswith("_id"):
                continue
            for t2 in schema.tables:
                if t2 != t and _is_primary_key(c, schema.columns[t2]):
                    _add_join(g, JoinStep(t, c, t2, c, "name"))


def _metrics_in_database(g: nx.DiGraph, metrics_path: str | Path) -> list[Metric]:
    """Governed metrics whose table, input columns and time column are all in this database."""
    loaded: list[Metric] = []
    for m in load_metrics(metrics_path):
        cols_ok = all(ref.startswith("metric:") or f"column:{ref}" in g for ref in m.derives_from)
        time_ok = m.time_column is None or f"column:{m.time_column}" in g
        if f"table:{m.table}" in g and cols_ok and time_ok:
            loaded.append(m)
    return loaded


def _input_metrics_loaded(metric: Metric, names: set[str]) -> bool:
    """True if every metric this one derives from is among ``names``."""
    inputs = [ref[len("metric:"):] for ref in metric.derives_from if ref.startswith("metric:")]
    return all(name in names for name in inputs)


def _add_metrics(g: nx.DiGraph, metrics: list[Metric]) -> None:
    """A node per metric, its ``derives_from`` edges, and a term node per synonym."""
    for m in metrics:
        g.add_node(f"metric:{m.name}", kind="metric", **m.model_dump())
    for m in metrics:
        for ref in m.derives_from:
            target = ref if ref.startswith("metric:") else f"column:{ref}"
            g.add_edge(f"metric:{m.name}", target, kind="derives_from")
        for syn in m.synonyms:
            term = f"term:{syn.lower()}"
            g.add_node(term, kind="term", phrase=syn.lower())
            g.add_edge(term, f"metric:{m.name}", kind="synonym_of")


def build_schema_graph(db_path: str | Path, metrics_path: str | Path = DEFAULT_METRICS) -> nx.DiGraph:
    """Tables, views, columns, join keys and governed metrics of one SQLite database, as a graph."""
    g = nx.DiGraph(db=Path(db_path).name, metrics_file=Path(metrics_path).name)
    schema = _read_schema(db_path)
    _add_tables(g, schema)
    _add_joins(g, schema)
    _add_datasets(g, metrics_path)

    in_database = _metrics_in_database(g, metrics_path)
    # An ambiguous word is kept if its options are in this database (inputs not checked).
    names = {m.name for m in in_database}
    _add_metrics(g, [m for m in in_database if _input_metrics_loaded(m, names)])
    g.graph["ambiguous"] = [a.model_dump() for a in load_ambiguous(metrics_path)
                            if all(o in names for o in a.options)]
    g.graph["dimensions"] = [d.model_dump() for d in load_dimensions(metrics_path)
                             if f"column:{d.column}" in g]
    return g


def to_json(g: nx.DiGraph) -> dict[str, Any]:
    """Stable, human-readable JSON: sorted nodes and edges, every attribute kept."""
    return {
        "graph": dict(g.graph),
        "nodes": [{"id": n, **g.nodes[n]} for n in sorted(g.nodes)],
        "edges": [{"source": u, "target": v, **d} for u, v, d in sorted(g.edges(data=True))],
    }


def write_json(g: nx.DiGraph, path: str | Path = DEFAULT_GRAPH_OUT) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json(g), indent=2) + "\n", encoding="utf-8")
    return path


def summary(g: nx.DiGraph) -> str:
    kinds = [d["kind"] for _, d in g.nodes(data=True)]
    edges = [d["kind"] for _, _, d in g.edges(data=True)]
    n = ", ".join(f"{kinds.count(k)} {k}s" for k in ("table", "column", "join", "metric", "term"))
    e = ", ".join(f"{edges.count(k)} {k}" for k in ("has_column", "joins_on", "derives_from",
                                                    "synonym_of"))
    return f"{n}; edges: {e}"


# --- link --------------------------------------------------------------------------------

@dataclass
class JoinStep:
    left_table: str
    left_column: str
    right_table: str
    right_column: str
    source: str

    def __str__(self) -> str:
        return (f"{self.left_table}.{self.left_column} = {self.right_table}.{self.right_column}"
                f"  ({self.source.replace('_', ' ')})")


@dataclass
class LinkResult:
    question: str
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)          # "table.column"
    join_path: list[JoinStep] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)          # primary first, then its inputs
    confidence: float = 0.0
    column_types: dict[str, str] = field(default_factory=dict)
    metric_definitions: dict[str, dict[str, Any]] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)    # node → why it was linked
    unexplained: list[str] = field(default_factory=list)      # content words no node matched
    unreachable: list[str] = field(default_factory=list)      # candidate tables with no join
    clarify: dict[str, Any] | None = None                     # {"ask", "phrase", "options"}
    filters: list[dict[str, Any]] = field(default_factory=list)   # resolved values, applied =
    time_range: dict[str, Any] | None = None                  # resolved dates, time column
    data_as_of: str | None = None                             # latest date in the metric data
    compare_periods: bool = False     # code runs the SQL once per period, then compares
    dimensions: list[dict[str, str]] = field(default_factory=list)   # governed group-by words
    time_grain: dict[str, Any] | None = None  # "by year": unit, column, expression, alias
    # The question reader (ADR-0032). ``rank``: {"order": "top"|"bottom", "n": N}, set only on
    # a reading the model made and code checked; ``sql_compile`` turns it into ORDER BY ...
    # LIMIT N. ``metric_ties``: other metrics whose phrase scored exactly as well as the one
    # picked ("profit by sales territory": "profit" and "sales" both one word; file order
    # decided). A tie is where the reader is asked for a second reading.
    rank: dict[str, Any] | None = None
    metric_ties: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def subset(self) -> dict[str, Any]:
        """Exactly what the SQL writer is allowed to see: nothing outside the link."""
        return {
            "tables": {t: {c.split(".", 1)[1]: self.column_types.get(c, "")
                           for c in self.columns if c.split(".", 1)[0] == t}
                       for t in self.tables},
            "join_path": [f"{j.left_table}.{j.left_column} = {j.right_table}.{j.right_column}"
                          for j in self.join_path],
            "metrics": {n: {k: d[k] for k in ("label", "expression", "grain", "time_column",
                                                "description")}
                        for n, d in self.metric_definitions.items()},
            **({"filters": [{"column": f["column"], "values": f["values"]}
                            for f in self.filters]} if self.filters else {}),
            **({"time_range": {k: self.time_range[k] for k in ("column", "start", "end")}}
               if self.time_range else {}),
            **({"data_as_of": self.data_as_of} if self.data_as_of else {}),
            **({"compare_periods": True} if self.compare_periods else {}),
            **({"group_by": [d["column"] for d in self.dimensions]} if self.dimensions else {}),
            **({"group_by_time": {
                "select": f"{self.time_grain['expression']} AS {self.time_grain['alias']}",
                "group_by": self.time_grain["expression"]}} if self.time_grain else {}),
        }


def in_order(phrase: list[str], words: list[str]) -> bool:
    """True if every word of ``phrase`` is in ``words``, in the same order (gaps allowed)."""
    it = iter(words)
    return bool(phrase) and all(w in it for w in phrase)


def contiguous(phrase: list[str], words: list[str]) -> bool:
    """True if ``phrase`` appears in ``words`` as one run, with no gap."""
    n = len(phrase)
    return bool(phrase) and any(words[i:i + n] == phrase for i in range(len(words) - n + 1))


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


def _metric_closure(g: nx.DiGraph, name: str) -> list[str]:
    """``name`` then every metric it derives from (depth first, no repeats)."""
    out: list[str] = []
    stack = [f"metric:{name}"]
    while stack:
        node = stack.pop(0)
        if node in out:
            continue
        out.append(node)
        stack += [v for _, v, d in g.out_edges(node, data=True)
                  if d["kind"] == "derives_from" and g.nodes[v]["kind"] == "metric"]
    return [n[len("metric:"):] for n in out]


# --- link, step 1: the metric ---------------------------------------------------------------

METRIC_FIELDS = ("label", "expression", "grain", "time_column", "description", "owner", "unit")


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


# --- link, steps 1b and 2: tables and columns ------------------------------------------------

@dataclass
class _Linking:
    """A link being built: the result, the candidate tables and columns in the order they were
    found (no repeats), name-word hits per table, and the question words explained so far."""
    result: LinkResult
    explained: set[str]
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    hits: dict[str, int] = field(default_factory=dict)

    def add_table(self, table: str) -> None:
        if table not in self.tables:
            self.tables.append(table)

    def add_column(self, column: str) -> None:
        if column not in self.columns:
            self.columns.append(column)

    def count_hits(self, table: str, words: int) -> None:
        self.hits[table] = self.hits.get(table, 0) + words


def _add_filter_columns(state: _Linking, g: nx.DiGraph, filter_columns: list[str]) -> None:
    """The columns a resolved value sits in, and their tables."""
    for column in filter_columns:
        if f"column:{column}" in g:
            state.add_table(column.split(".", 1)[0])
            state.add_column(column)
            state.result.evidence.setdefault(f"column:{column}", "a value in the question")


def _add_metric(state: _Linking, g: nx.DiGraph, reading: MetricReading) -> None:
    """The picked metric and every metric it derives from, with their tables and columns."""
    res = state.result
    res.evidence[f"metric:{reading.name}"] = f"matched {reading.phrase!r}"
    for name in _metric_closure(g, reading.name):
        data = g.nodes[f"metric:{name}"]
        res.metrics.append(name)
        res.metric_definitions[name] = {key: data[key] for key in METRIC_FIELDS}
        state.add_table(data["table"])
        for ref in data["derives_from"]:
            if not ref.startswith("metric:"):
                state.add_table(ref.split(".", 1)[0])
                state.add_column(ref)
        if data["time_column"]:
            state.add_column(data["time_column"])


def _dimension_phrases(g: nx.DiGraph, q: list[str], metric_words: set[str]) -> list[tuple[str, dict]]:
    """(phrase, dimension) for each governed dimension phrase found in the question as one run,
    longest first, file order breaking ties. A phrase that is only the metric's words is skipped."""
    found: list[tuple[int, int, str, dict[str, Any]]] = []
    for order, dimension in enumerate(g.graph.get("dimensions", [])):
        for phrase in [dimension["label"], *dimension["synonyms"]]:
            phrase_words = tokens(phrase)
            if contiguous(phrase_words, q) and not set(phrase_words) <= metric_words:
                found.append((len(phrase_words), -order, phrase, dimension))
    ranked = sorted(found, key=lambda entry: entry[:2], reverse=True)
    return [(phrase, dimension) for _, _, phrase, dimension in ranked]


def _add_dimensions(state: _Linking, g: nx.DiGraph, q: list[str], metric_words: set[str]) -> set[str]:
    """Governed dimensions the question groups or slices by; returns the words they claimed."""
    res = state.result
    dim_words: set[str] = set()
    for phrase, dimension in _dimension_phrases(g, q, metric_words):
        phrase_words = set(tokens(phrase))
        if phrase_words & dim_words:
            continue
        dim_words |= phrase_words
        if any(x["column"] == dimension["column"] for x in res.dimensions):
            continue
        state.add_table(dimension["column"].split(".", 1)[0])
        state.add_column(dimension["column"])
        res.dimensions.append({"phrase": phrase, "column": dimension["column"],
                               "label": dimension["label"]})
        res.evidence[f"column:{dimension['column']}"] = f"governed dimension {phrase!r}"
    state.explained |= dim_words
    return dim_words


def _add_tables_by_name(state: _Linking, g: nx.DiGraph, qset: set[str], metric_words: set[str],
                        dim_words: set[str]) -> set[str]:
    """Tables whose name words are all in the question; returns those words."""
    table_words: set[str] = set()
    for node, data in g.nodes(data=True):
        if data["kind"] != "table" or data.get("view"):   # a view is reached through its metrics
            continue
        name_words = set(tokens(data["name"])) - TABLE_PREFIXES
        if not name_words or not name_words <= qset:
            continue
        if name_words <= metric_words:     # "reseller sales" names a metric, not DimReseller
            continue
        if name_words <= dim_words:        # "product category" was read as a dimension
            continue
        table_words |= name_words
        state.add_table(data["name"])
        state.count_hits(data["name"], len(name_words))
        state.result.evidence[node] = f"table name {data['name']!r}"
    state.explained |= table_words
    return table_words


@dataclass
class _ColumnHit:
    """A column whose significant name words are all in the question."""
    node: str
    table: str
    name: str
    words: set[str]


def _column_words(data: dict[str, Any]) -> set[str]:
    """The significant words of a column's name: not generic, not its own table's name."""
    own = set(tokens(data["table"])) - TABLE_PREFIXES
    return {word for word in tokens(data["name"]) if word not in GENERIC and word not in own}


def _column_hits(g: nx.DiGraph, qset: set[str], candidate_tables: list[str], dim_words: set[str],
                 table_words: set[str]) -> list[_ColumnHit]:
    """Columns (not keys) whose every significant name word is in the question."""
    hits = []
    for node, data in g.nodes(data=True):
        if data["kind"] != "column" or is_key(data["name"]):
            continue
        words = _column_words(data)
        if not words or not words <= qset:       # every significant part, not one
            continue
        if words <= TIME_WORDS:                  # "month" is a time phrase, not DimDate
            continue
        if words <= dim_words:                   # a governed dimension decided these words
            continue
        if words <= table_words and data["table"] not in candidate_tables:
            continue                             # "product category" is DimProductCategory
        hits.append(_ColumnHit(node, data["table"], data["name"], words))
    return hits


def _add_columns_by_name(state: _Linking, g: nx.DiGraph, qset: set[str], dim_words: set[str],
                         table_words: set[str]) -> None:
    """Columns by name; a hit whose words are inside another hit's words loses."""
    hits = _column_hits(g, qset, state.tables, dim_words, table_words)
    for hit in hits:
        if any(hit.words < other.words for other in hits):
            continue                             # "type" loses to "business type"
        state.explained |= hit.words
        state.add_table(hit.table)
        state.add_column(f"{hit.table}.{hit.name}")
        state.count_hits(hit.table, len(hit.words))
        state.result.evidence.setdefault(hit.node, f"column word {sorted(hit.words)[0]!r}")


# --- link, step 3: the join path ---------------------------------------------------------------

def _pick_anchor_table(metrics: list[str], hits: dict[str, int], candidate_tables: list[str],
                       g: nx.DiGraph) -> str:
    """The table the join path starts from: the metric's table, else the best word match."""
    if metrics:
        return g.nodes[f"metric:{metrics[0]}"]["table"]
    if hits:
        return min(hits, key=lambda table: (-hits[table], table))
    return candidate_tables[0]


def _table_graph(g: nx.DiGraph, anchor: str, one_way: bool) -> nx.Graph:
    """Tables joined by the schema's joins: many side → one side only when ``one_way``."""
    table_graph = nx.DiGraph()
    table_graph.add_node(anchor)
    for node, data in g.nodes(data=True):
        if data["kind"] == "join":
            table_graph.add_edge(data["left_table"], data["right_table"], join=node)
    return table_graph if one_way else table_graph.to_undirected()


def _follow_path(state: _Linking, g: nx.DiGraph, table_graph: nx.Graph, path: list[str],
                 tables: list[str]) -> None:
    """The tables (added to ``tables``) and join steps along one path from the anchor."""
    res = state.result
    for left, right in zip(path, path[1:], strict=False):
        for table in (left, right):
            if table not in tables:
                tables.append(table)
                res.evidence.setdefault(f"table:{table}", "on the join path")
        data = g.nodes[table_graph.edges[left, right]["join"]]
        step = JoinStep(data["left_table"], data["left_column"], data["right_table"],
                        data["right_column"], data["source"])
        if step not in res.join_path:
            res.join_path.append(step)
            state.add_column(f"{step.left_table}.{step.left_column}")
            state.add_column(f"{step.right_table}.{step.right_column}")


def _join_tables(state: _Linking, g: nx.DiGraph, anchor: str) -> list[str]:
    """Each candidate table joined to the anchor by the shortest path; the tables in path order.
    A lookup with no measure cannot fan out a sum, so it may join either way."""
    res = state.result
    table_graph = _table_graph(g, anchor, one_way=bool(res.metrics))
    tables = [anchor]
    for table in state.tables:
        if table == anchor:
            continue
        try:
            path = nx.shortest_path(table_graph, anchor, table)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            res.unreachable.append(table)
            continue
        _follow_path(state, g, table_graph, path, tables)
    return tables


def _label_columns(g: nx.DiGraph, table: str) -> list[str]:
    """A table's label columns (``*_name``, ``*Name``), else its text columns that are not keys."""
    columns = [g.nodes[n] for n in g.successors(f"table:{table}")]
    labels = [c["name"] for c in columns if is_label(c["name"])]
    return labels or [c["name"] for c in columns if not is_key(c["name"]) and c["type"] == "TEXT"]


def _has_content_column(columns: list[str], table: str) -> bool:
    """True if one of ``columns`` (``table.column``) is a column of ``table`` and not a key."""
    for column in columns:
        table_name, column_name = column.split(".", 1)
        if table_name == table and not is_key(column_name):
            return True
    return False


def _link_tables(state: _Linking, g: nx.DiGraph) -> None:
    """The join path from the anchor, then the columns the SQL writer may see."""
    res = state.result
    anchor = _pick_anchor_table(res.metrics, state.hits, state.tables, g)
    tables = _join_tables(state, g, anchor)
    res.tables = tables
    # A table linked only by its name gets its label column(s) (*_name, *Name; else its
    # text columns) so the answer can say which team or region, not just which key. A
    # table that is only on the join path gets none: nobody asked for its names, and
    # offering them ("Sales by category": product, model, subcategory names) invites the
    # writer to group by the wrong one.
    for table in tables:
        if table in state.tables and not _has_content_column(state.columns, table):
            for name in _label_columns(g, table):
                state.add_column(f"{table}.{name}")
    res.columns = [c for c in state.columns if c.split(".", 1)[0] in tables]
    res.column_types = {c: g.nodes[f"column:{c}"]["type"] for c in res.columns}


def _confidence(res: LinkResult, qset: set[str], explained: set[str]) -> float:
    """The documented heuristic: a metric found, every table joined, words explained."""
    coverage = 1.0 if not qset else len(qset & explained) / len(qset)
    return round(W_METRIC * bool(res.metrics) + W_JOINED * (not res.unreachable)
                 + W_COVERAGE * coverage, 2)


def link(question: str, g: nx.DiGraph, *, metric: str | None = None,
         filter_columns: list[str] | None = None, explained_words: set[str] | None = None,
         ) -> LinkResult:
    """Deterministic schema linking: candidates by lexical overlap, joins by shortest path.

    ``metric`` forces the primary metric (the user's answer to a clarifying question).
    ``filter_columns`` (``table.column``) are columns a resolved value sits in: their tables
    join the candidates. ``explained_words`` are word stems already understood elsewhere
    (a resolved value, a resolved time phrase).
    """
    q = tokens(question)
    qset = set(q)
    res = LinkResult(question=question)
    state = _Linking(res, set(qset & TIME_WORDS) | (set(explained_words or ()) & qset))

    # 1. Metrics: a name or synonym matches if all its word stems are in the question.
    #    A match is "own" when it needs no word that sits inside a column or table name in
    #    the question ("sales" in "by sales territory region" belongs to the column). An own
    #    match beats one that borrows such a word, whatever their lengths: "total units by
    #    sales territory region" is total units, not "total ... sales" (ADR-0034, defect b).
    reading = _read_metric(q, g, metric)
    res.metric_ties = reading.ties
    res.clarify = reading.clarify
    state.explained |= reading.words
    metric_words = reading.metric_words

    _add_filter_columns(state, g, filter_columns or [])
    if reading.name:
        _add_metric(state, g, reading)

    # 1b. Dimensions (``dimensions:`` in the metrics file): a governed word for the column to
    #     group or slice by. "category" alone is the product category; "promotion category"
    #     is the promotion's (the longer phrase claims the word first). A word a dimension
    #     claimed is not linked again by table or column name below, so a bare "category"
    #     can no longer land on whichever table happens to have a *Category column.
    dim_words = _add_dimensions(state, g, q, metric_words)

    # 2. Tables and columns by name. Key columns (*_id) are linked only through joins. A
    #    column links only if every significant part of its name is in the question
    #    ("unit price", not just "units"); a part equal to its own table's name ("customer"
    #    in customers.customer_name) and generic parts (id, name, at) do not count.
    table_words = _add_tables_by_name(state, g, qset, metric_words, dim_words)
    _add_columns_by_name(state, g, qset, dim_words, table_words)

    # 3. Join path: shortest path from the anchor along joins, many side → one side only.
    if state.tables:
        _link_tables(state, g)

    res.unexplained = [word for word in dict.fromkeys(q) if word not in state.explained]
    if res.tables:
        res.confidence = _confidence(res, qset, state.explained)
    return res


def format_link(r: LinkResult) -> str:
    lines = [f"linked  confidence {r.confidence:.2f}"
             + (f"  (unexplained words: {', '.join(r.unexplained)})" if r.unexplained else "")]
    lines.append(f"  tables   {', '.join(r.tables) or '-'}")
    lines.append(f"  columns  {', '.join(r.columns) or '-'}")
    lines.append("  joins    " + ("; ".join(str(j) for j in r.join_path) or "- (single table)"))
    for i, name in enumerate(r.metrics):
        d = r.metric_definitions[name]
        tag = "metric  " if i == 0 else "  input "
        lines.append(f"  {tag} {name} = {d['expression']}  [owner: {d['owner']}]")
    if not r.metrics:
        lines.append("  metric   - (no governed metric matched)")
    if r.unreachable:
        lines.append(f"  unreachable (no join path): {', '.join(r.unreachable)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the schema graph of a SQLite DB and write JSON.")
    ap.add_argument("--db", required=True)
    ap.add_argument("--metrics", default=str(DEFAULT_METRICS))
    ap.add_argument("--out", default=str(DEFAULT_GRAPH_OUT))
    args = ap.parse_args(argv)
    g = build_schema_graph(args.db, args.metrics)
    out = write_json(g, args.out)
    print(f"schema graph of {args.db}: {summary(g)}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
