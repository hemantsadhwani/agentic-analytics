"""Print the block contract as JSON Schema (``--schema``); the web types are generated from it."""

from __future__ import annotations

import json
import sys

from agentic_reporting.agents.sales_chat.blocks.contract import schema


def main(argv: list[str] | None = None) -> int:
    """Print the schema and return 0; without ``--schema`` print the usage and return 2."""
    args = sys.argv[1:] if argv is None else argv
    if args == ["--schema"]:
        print(json.dumps(schema(), indent=2, sort_keys=True))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
