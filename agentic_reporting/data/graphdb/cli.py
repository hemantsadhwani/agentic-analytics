"""The command: load one database's graph and check that the server holds exactly the plan."""

from __future__ import annotations

import argparse
import time

from agentic_reporting.data.graphdb.backends import connect_backend, env_backend
from agentic_reporting.data.graphdb.loading import diff, load, read_graph
from agentic_reporting.data.graphdb.naming import DEFAULT_NS
from agentic_reporting.data.graphdb.plan import build_lpg
from agentic_reporting.data.graphdb.queries import CypherKG


def main(argv: list[str] | None = None) -> int:
    """Run the command; 1 when the database differs from the plan, 2 when no server is named."""
    ap = argparse.ArgumentParser(description="Load one database's knowledge graph into the graph "
                                             "database (NEPTUNE_GRAPH_ID, or NEO4J_URI/USER/PASSWORD) "
                                             "and check parity.")
    ap.add_argument("--db", required=True, help="the warehouse (SQLite) whose graph to load")
    ap.add_argument("--ns", default=DEFAULT_NS, help="namespace label (default %(default)s)")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 if the database differs")
    args = ap.parse_args(argv)
    kind = env_backend()
    if kind is None:
        print("set NEPTUNE_GRAPH_ID (Neptune), or NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD "
              "(nothing is read from the repo)")
        return 2
    plan = build_lpg(args.db)
    backend = connect_backend(patient=True)    # a load can wait while Neptune answers 502
    t0 = time.perf_counter()
    try:
        if not args.check:
            print(f"loaded {args.db} into {kind} :{args.ns}: {load(backend, plan, args.ns)}")
        problems = diff(plan, read_graph(backend, args.ns))
        nodes, rels = CypherKG(backend, args.ns).counts()
    finally:
        backend.close()
    print(f"{kind} :{args.ns}: {len(plan.nodes)} nodes, {len(plan.rels)} relationships "
          f"({time.perf_counter() - t0:.1f}s); " + ", ".join(f"{k} {v}" for k, v in sorted(rels.items())))
    if problems:
        print("differs from the plan:\n  " + "\n  ".join(problems))
        return 1
    print("parity: the database equals the plan (every node, label, property and edge)")
    return 0
