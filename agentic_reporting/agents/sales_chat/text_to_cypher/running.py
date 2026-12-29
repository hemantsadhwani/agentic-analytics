"""Run a guarded query on one namespace, read-only, with a time limit and a row cap."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.text_to_cypher.guard_rules import CypherRefused, guard
from agentic_reporting.agents.sales_chat.text_to_cypher.names import resolve
from agentic_reporting.agents.sales_chat.text_to_cypher.patterns import NODE_RE, mask_strings
from agentic_reporting.agents.sales_chat.text_to_cypher.writer import WrittenCypher, write_cypher
from agentic_reporting.core import progress
from agentic_reporting.core.providers.base import Provider
from agentic_reporting.data.graphdb import DEFAULT_NS, GraphError, GraphSchema, as_backend, ident

ROW_CAP = 200
TIMEOUT_S = 5.0


@dataclass
class CypherResult:
    """The rows of one query, and the text that really ran."""
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    cypher: str                    # as executed (namespace label added)


def scope(cypher: str, ns: str = DEFAULT_NS) -> str:
    """Add the namespace label to every labelled node pattern (``(p:Product`` → ``(p:Product:NS``)."""
    ns = ident(ns)
    masked = mask_strings(cypher)
    out, last = [], 0
    for m in NODE_RE.finditer(masked):
        end = m.end(1)
        out.append(cypher[last:end] + f":{ns}")
        last = end
    out.append(cypher[last:])
    return "".join(out)


@dataclass(frozen=True)
class GraphTarget:
    """The graph a query runs on: its backend and schema, the namespace label every node
    pattern is scoped to, and the database (Neo4j; None = the default)."""
    backend: Any
    schema: GraphSchema
    ns: str = DEFAULT_NS
    database: str | None = None


def run_read(target: GraphTarget, cypher: str, row_cap: int = ROW_CAP,
             timeout_s: float = TIMEOUT_S) -> CypherResult:
    """Guard, scope to the namespace, run read-only with a server-side timeout; at most ``row_cap``
    rows. Read-only on Neo4j = a read transaction; on Neptune = the caller's IAM policy."""
    scoped = scope(guard(cypher, target.schema), target.ns)
    keys, rows = as_backend(target.backend, target.database).read_rows(scoped, row_cap, timeout_s)
    return CypherResult(keys, rows[:row_cap], len(rows) > row_cap, scoped)


def ask(question: str, provider: Provider, target: GraphTarget, idx: Any,
        spec: Any) -> tuple[WrittenCypher, CypherResult]:
    """``write_cypher`` then ``run_read``; a server error (bad syntax) gets one repair turn."""
    schema = target.schema
    names = resolve(question, idx, spec)
    with progress.stage("write_cypher"):
        written = write_cypher(question, names, schema, provider)
    try:
        with progress.stage("run_cypher"):
            return written, run_read(target, written.cypher)
    except GraphError as e:
        err = (written.cypher, e.message)
    with progress.stage("write_cypher"):
        again = write_cypher(question, names, schema, provider, error=err)
    again.cost_usd += written.cost_usd
    again.input_tokens += written.input_tokens
    again.output_tokens += written.output_tokens
    again.repaired = True
    again.repair_reasons = [*written.repair_reasons, f"graph: {err[1][:120]}", *again.repair_reasons]
    again.first_cypher = written.first_cypher or written.cypher
    try:
        with progress.stage("run_cypher"):
            return again, run_read(target, again.cypher)
    except GraphError as e:
        raise CypherRefused(f"the query failed in the graph database twice: {e.message}") from e
