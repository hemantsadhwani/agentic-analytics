"""Build the schema graph of one database and write it as JSON.

    python -m agentic_reporting.data.schema_graph --db samples/sales.sqlite
"""

from __future__ import annotations

import argparse
import sys

from agentic_reporting.data.schema_graph.build import (
    DEFAULT_GRAPH_OUT,
    build_schema_graph,
    summary,
    write_json,
)
from agentic_reporting.data.schema_graph.metrics_file import DEFAULT_METRICS


def main(argv: list[str] | None = None) -> int:
    """Build the graph, write the JSON file and print what is in it."""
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
