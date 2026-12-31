"""The two servers behind one interface: Neptune Analytics (deployed) and Neo4j (the test engine)."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from agentic_reporting.core import jsonlines

QUERY_TIMEOUT_S = 10.0
BAD_GATEWAY = 502
# What a read-only caller of a Neptune graph session needs: its queries also start the idle
# compute, which is StartGraph (compute only; it reads and writes no data).
NEPTUNE_READER_ACTIONS = ("neptune-graph:ReadDataViaQuery", "neptune-graph:StartGraph")


class GraphError(RuntimeError):
    """The graph server refused or failed a query: syntax, constraint, access, timeout."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code, self.message = code, message


class GraphStopped(GraphError):
    """The server stopped a runaway query: past its timeout, or past the memory it may use."""


class GraphTimeout(GraphStopped):
    """The query ran past its server-side timeout and was stopped."""


class Neo4jBackend:
    """Neo4j 5 through the official driver: the test engine in CI."""

    kind = "neo4j"

    def __init__(self, driver: Any, database: str | None = None) -> None:
        self.driver, self.database = driver, database

    def _error(self, e: Any) -> GraphError:
        code = getattr(e, "code", "") or ""
        text = f"{code}: {getattr(e, 'message', None) or e}"
        return (GraphTimeout if re.search(r"(?i)time[ds]? ?out|terminated", text) else GraphError)(text, code)

    def write(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Run a query that may write; its rows."""
        from neo4j.exceptions import Neo4jError

        try:
            records = self.driver.execute_query(query, params, database_=_db(self.database)).records
        except Neo4jError as e:
            raise self._error(e) from e
        return [dict(r) for r in records]

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Run a read-only query with the time limit; its rows."""
        from neo4j import Query, RoutingControl
        from neo4j.exceptions import Neo4jError

        try:
            records, _, _ = self.driver.execute_query(Query(query, timeout=QUERY_TIMEOUT_S), params,
                                                      database_=_db(self.database),
                                                      routing_=RoutingControl.READ)
        except Neo4jError as e:
            raise self._error(e) from e
        return [dict(r) for r in records]

    def read_rows(self, query: str, row_cap: int, timeout_s: float) -> tuple[list[str], list[list[Any]]]:
        """In a read transaction (the server refuses a write there), with a timeout; row_cap + 1 rows."""
        from neo4j import READ_ACCESS, unit_of_work
        from neo4j.exceptions import Neo4jError

        @unit_of_work(timeout=timeout_s)
        def work(tx: Any) -> tuple[list[str], list[list[Any]]]:
            result = tx.run(query)
            records = result.fetch(row_cap + 1)
            keys = list(result.keys())
            result.consume()
            return keys, [list(r.values()) for r in records]

        try:
            with self.driver.session(database=_db(self.database), default_access_mode=READ_ACCESS) as s:
                return s.execute_read(work)
        except Neo4jError as e:
            raise self._error(e) from e

    def merge_node(self, ns: str) -> str:
        """The clause that finds or creates a node by its key."""
        return f"MERGE (n:{ns} {{iri: r.iri}})"

    def node(self, ns: str, var: str, ref: str) -> str:
        """A node pattern found by key; ``ref`` holds ``iri`` and ``id`` (the constraint indexes iri)."""
        return f"({var}:{ns} {{iri: {ref}.iri}})"

    def ensure_schema(self, ns: str) -> None:
        """One uniqueness constraint per namespace (``iri``), and lookup indexes for the queries."""
        self.write(f"CREATE CONSTRAINT {ns.lower()}_iri_unique IF NOT EXISTS "
                   f"FOR (n:{ns}) REQUIRE n.iri IS UNIQUE")
        for label, prop in (("BusinessEntity", "name"), ("BusinessEntity", "matchKey"),
                            ("BusinessEntity", "column"), ("Chunk", "id"), ("Metric", "name"),
                            ("MetricGroup", "name")):
            self.write(f"CREATE INDEX kg_{label.lower()}_{prop.lower()} IF NOT EXISTS "
                       f"FOR (n:{label}) ON (n.{prop})")

    def drop_schema(self, ns: str) -> None:
        """Drop the namespace's constraint."""
        for name in constraint_names(ns):
            self.write(f"DROP CONSTRAINT {name} IF EXISTS")

    def close(self) -> None:
        """Close the driver's connections."""
        self.driver.close()


def _bad_gateway(error: Any) -> bool:
    """Neptune's front door answered 502: the query did not reach a working graph."""
    response = error.response
    return (response.get("ResponseMetadata", {}).get("HTTPStatusCode") == BAD_GATEWAY
            or response.get("Error", {}).get("Code") == str(BAD_GATEWAY))


def _graph_error(code: str, msg: str) -> GraphError:
    """Neptune's refusal as one of our errors: a timeout, a stopped query, or any other."""
    low = msg.lower()
    cls = (GraphTimeout if "deadline exceeded" in low or "timeout" in code.lower()
           else GraphStopped if "out of memory" in low else GraphError)
    return cls(f"{code}: {msg}", code)


class NeptuneBackend:
    """Amazon Neptune Analytics, openCypher over the ``ExecuteQuery`` API, signed with IAM.

    Deployed as a graph session (``computeConfiguration.graphSession``): the first query after an
    idle spell starts the compute (seconds), later ones are fast. Neptune asks the client to
    resubmit some queries ("please resubmit the query", seen right after a start); those are
    retried here with a short backoff, the rest raise ``GraphError``.

    ``patient``: also wait through "502: Bad Gateway" (seen on a deploy: three answers within
    seconds, normal again minutes later). For a batch caller such as the load command, whose
    writes may be repeated. A caller with a person waiting stays impatient and uses its fallback.
    """

    kind = "neptune"
    RETRIES = 4
    GATEWAY_WAITS_S = (5.0, 10.0, 20.0, 30.0, 30.0)   # a patient caller's waits after a 502: 95 s in all

    def __init__(self, graph_id: str, client: Any = None, region: str | None = None,
                 patient: bool = False) -> None:
        if client is None:
            import boto3

            client = boto3.client("neptune-graph",
                                  region_name=region or os.environ.get("AWS_REGION", "ap-south-1"))
        self.graph_id, self.client = graph_id, client
        self.gateway_waits = self.GATEWAY_WAITS_S if patient else ()

    def _run(self, query: str, params: dict[str, Any],
             timeout_s: float | None = None) -> list[dict[str, Any]]:
        from botocore.exceptions import ClientError

        kw: dict[str, Any] = {"graphIdentifier": self.graph_id, "queryString": query,
                              "language": "OPEN_CYPHER"}
        if params:
            kw["parameters"] = params
        if timeout_s:
            kw["queryTimeoutMilliseconds"] = max(1, int(timeout_s * 1000))
        resubmit_waits = iter(0.5 * 2 ** attempt for attempt in range(self.RETRIES - 1))
        gateway_waits = iter(self.gateway_waits)
        while True:
            try:
                resp = self.client.execute_query(**kw)
                return json.loads(resp["payload"].read()).get("results", [])
            except ClientError as e:
                err = e.response.get("Error", {})
                code, msg = err.get("Code", ""), err.get("Message", "")
                if "resubmit" in msg.lower():
                    wait = next(resubmit_waits, None)
                elif _bad_gateway(e):
                    wait = next(gateway_waits, None)
                    if wait is not None:
                        jsonlines.emit({"event": "graph_wait", "status": BAD_GATEWAY, "wait_s": wait})
                else:
                    wait = None
                if wait is None:
                    raise _graph_error(code, msg) from e
                time.sleep(wait)

    def write(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Run a query that may write; its rows."""
        return self._run(query, params)

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Run a query with the time limit; its rows."""
        return self._run(query, params, QUERY_TIMEOUT_S)

    def read_rows(self, query: str, row_cap: int, timeout_s: float) -> tuple[list[str], list[list[Any]]]:
        """Columns in RETURN order (the JSON keeps it). Read-only is the caller's IAM policy."""
        rows = self._run(query, {}, timeout_s)
        keys = list(rows[0]) if rows else []
        return keys, [[r.get(k) for k in keys] for r in rows[:row_cap + 1]]

    def merge_node(self, ns: str) -> str:
        """The clause that finds or creates a node by its id."""
        return f"MERGE (n:{ns} {{`~id`: r.id}})"

    def node(self, ns: str, var: str, ref: str) -> str:
        """By node id: a direct lookup. A property match has no index here, and two of them in one
        MATCH build every pair of nodes (out of memory on AdventureWorks)."""
        return f"({var}:{ns} {{`~id`: {ref}.id}})"

    def ensure_schema(self, ns: str) -> None:
        """Nothing to create: the node id (``~id`` = namespace/iri) is unique by itself."""

    def drop_schema(self, ns: str) -> None:
        """Nothing to drop."""

    def close(self) -> None:
        """The client holds no connection."""


GraphBackend = Neo4jBackend | NeptuneBackend


def env_config() -> dict[str, str] | None:
    """NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD from the environment, or None if any is unset."""
    keys = ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD")
    if not all(os.environ.get(k) for k in keys):
        return None
    return {"uri": os.environ["NEO4J_URI"], "user": os.environ["NEO4J_USER"],
            "password": os.environ["NEO4J_PASSWORD"], "database": os.environ.get("NEO4J_DATABASE", "neo4j")}


def env_backend() -> str | None:
    """Which server the environment names: ``neptune`` (NEPTUNE_GRAPH_ID), ``neo4j``, or None."""
    if os.environ.get("NEPTUNE_GRAPH_ID"):
        return "neptune"
    return "neo4j" if env_config() else None


def connect(cfg: dict[str, str] | None = None) -> Any:
    """A Neo4j driver (connectivity checked)."""
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:   # pragma: no cover - exercised only without the extra
        raise ImportError('Neo4j needs the optional extra: pip install -e ".[graphdb]"') from exc
    cfg = cfg or env_config()
    if cfg is None:
        raise RuntimeError("set NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD")
    driver = GraphDatabase.driver(cfg["uri"], auth=(cfg["user"], cfg["password"]))
    driver.verify_connectivity()
    return driver


def connect_backend(patient: bool = False) -> GraphBackend:
    """The server the environment names: Neptune if NEPTUNE_GRAPH_ID is set, else Neo4j.

    ``patient``: a batch caller that can wait through Neptune's "502: Bad Gateway" (``NeptuneBackend``)."""
    if os.environ.get("NEPTUNE_GRAPH_ID"):
        return NeptuneBackend(os.environ["NEPTUNE_GRAPH_ID"], patient=patient)
    return Neo4jBackend(connect())


def as_backend(x: Any, database: str | None = None) -> GraphBackend:
    """A backend (anything with ``read_rows``) as is; a bare Neo4j driver wrapped."""
    return x if hasattr(x, "read_rows") else Neo4jBackend(x, database)


def _db(cfg_db: str | None) -> str:
    """The Neo4j database: the one given, else ``NEO4J_DATABASE``, else ``neo4j``."""
    return cfg_db or os.environ.get("NEO4J_DATABASE", "neo4j")


def constraint_names(ns: str) -> list[str]:
    """The names of a namespace's uniqueness constraints in Neo4j."""
    return [f"{ns.lower()}_iri_unique"]
