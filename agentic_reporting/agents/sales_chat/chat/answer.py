"""``ChatAnswer``: what every route returns, from the sentence to the cost."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Status = Literal["answered", "clarify", "not_understood", "refused", "unavailable", "limited"]


@dataclass
class ChatAnswer:
    """One answer, whichever route gave it: the text, the rows behind it, and how it was made."""
    status: Status
    question: str
    text: str
    options: list[dict[str, Any]] = field(default_factory=list)
    sql: str | None = None
    cypher: str | None = None                   # graph route: the query as run (read-only)
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    truncated: bool = False
    assumptions: list[str] = field(default_factory=list)
    understood: list[dict[str, str]] = field(default_factory=list)   # words → meaning, source
    metric: dict[str, Any] | None = None
    filters: list[dict[str, Any]] = field(default_factory=list)
    time_range: dict[str, Any] | None = None
    compare: dict[str, Any] | None = None     # relation, rule, second_range, second_sql
    data_as_of: str | None = None
    answer_mode: Literal["template", "model", "quote", "code", "none"] = "none"
    route: Literal["sql", "documents", "forecast", "graph", "memory", "investigate",
                   "none"] = "none"
    citations: list[dict[str, str]] = field(default_factory=list)   # documents: {"id", "title"}
    check: dict[str, Any] | None = None
    sql_repaired: bool = False
    repair_reasons: list[str] = field(default_factory=list)
    first_sql: str | None = None
    tables: list[str] = field(default_factory=list)
    join_path: list[str] = field(default_factory=list)
    tool: dict[str, Any] | None = None          # forecast route: name, arguments, path, repaired
    forecast_meta: dict[str, Any] | None = None  # forecast route: the tool's provenance
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    reader: dict[str, Any] | None = None    # the question reader's call, if made (ADR-0032)
    # A "why did it change" investigation (ADR-0035): a WireInvestigation dump. Left out of
    # ``to_dict`` when None, so every other answer's body is exactly what it was.
    investigation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """The answer as plain data, for JSON and the page."""
        d = asdict(self)
        if d["investigation"] is None:
            d.pop("investigation")
        return d
