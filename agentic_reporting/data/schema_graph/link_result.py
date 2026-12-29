"""What a link returns: the join steps, the tables, columns and metrics, and why each was picked."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class JoinStep:
    """One join between two tables: the key on the left, the table it points to on the right."""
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
    """What the question is about: tables, columns, joins and metrics, and why each was linked."""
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
        """The whole result as plain data."""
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


def format_link(r: LinkResult) -> str:
    """The result as a few lines of text, for the command line."""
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
