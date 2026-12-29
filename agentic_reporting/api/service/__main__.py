"""Run the service on this machine: ``python -m agentic_reporting.api.service --port 8080``."""

from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    """Run the service locally on the fake model (no AWS): ``python -m agentic_reporting.api.service``."""
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--provider", default=os.environ.get("LLM_PROVIDER", "fake"))
    args = ap.parse_args(argv)
    os.environ.setdefault("DEMO_ENABLED", "true")
    os.environ["LLM_PROVIDER"] = args.provider
    os.environ.setdefault("EMBEDDER", "fake" if args.provider == "fake" else "titan")
    import uvicorn
    uvicorn.run("agentic_reporting.api.service:app", host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
