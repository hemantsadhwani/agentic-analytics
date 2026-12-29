"""Local mode: the real agent on a laptop, with local sign-in.

    python -m demand_agent --port 8770 --db samples/adventureworks.sqlite \\
        --store forecasting/out/forecast_store.sqlite --dev-key-out .demand_dev_key.json

The same app, door, executor, worker and rules as in the cloud. What differs:

* **sign-in** uses an RSA key made at start (``devkeys.py``): tokens have Cognito's claims and
  go through the same ``TokenVerifier``; ``--dev-key-out`` writes the private key and the
  local client ids, so a local caller can mint an agent token and user tokens
  (``DevKeys.load``). Local mode refuses to start inside AWS Lambda;
* **tasks** live in SQLite (``--tasks``, default in memory) with the same conditional rules;
* **the worker** runs on a background thread, reading ``--db`` and ``--store`` directly;
* **the note**: the offline ``NoteFake`` by default (it writes a correct note from the facts,
  so the check runs and the note source is "model", at $0). ``--provider bedrock-converse``
  calls the real model (``--model``, default Gemma 3 12B) and costs money.
"""

from __future__ import annotations

import argparse
import threading
from pathlib import Path
from typing import Any

from demand_agent.config import DEFAULT_DAILY_CAP, refuse_in_lambda

AGENT_CLIENT = "local-agent"
WEB_CLIENT = "local-web"
RESOURCE = "local-demand"


def thread_dispatch(review: Any, deps: Any) -> Any:
    """Start the worker on a thread. As in the cloud, the worker gets the door's span as its
    parent (``lambda_front.worker_event`` there), so a local review is one trace too."""
    import agentic_reporting.core.tracing as tracing

    def dispatch(task_id: str, trace_id: str) -> None:
        parent = tracing.traceparent()

        def run() -> None:
            with tracing.remote(parent), tracing.observation(
                    "demand-planner", as_type="agent", kind="consumer",
                    metadata={"task": task_id, "part": "worker"}):
                review(task_id, trace_id, deps)
            tracing.flush()
        threading.Thread(target=run, name=f"review-{task_id[:8]}", daemon=True).start()
    return dispatch


def main(argv: list[str] | None = None) -> int:
    refuse_in_lambda("local mode (python -m demand_agent)")
    ap = argparse.ArgumentParser(prog="python -m demand_agent", description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--db", type=Path, required=True, help="the warehouse SQLite file")
    ap.add_argument("--store", type=Path, required=True, help="the forecast store SQLite file")
    ap.add_argument("--tasks", default=":memory:", help="SQLite file for tasks (default: memory)")
    ap.add_argument("--provider", choices=["fake", "bedrock-converse"], default="fake")
    ap.add_argument("--model", default=None, help="Bedrock model id for the note")
    ap.add_argument("--daily-cap", type=int, default=DEFAULT_DAILY_CAP)
    ap.add_argument("--dev-key-out", type=Path, help="write the local signing key here (JSON)")
    args = ap.parse_args(argv)
    for p in (args.db, args.store):
        if not p.is_file():
            ap.error(f"{p} does not exist")

    import uvicorn

    from agentic_reporting.core.tokens import TokenVerifier
    from demand_agent.app import Deps, build_app
    from demand_agent.devkeys import DevKeys
    from demand_agent.door import Signin
    from demand_agent.note import NoteFake
    from demand_agent.taskstore import ReviewStore, SqliteTable
    from demand_agent.worker import DEFAULT_MODEL, WorkerDeps, review

    keys = DevKeys()
    url = f"http://{args.host}:{args.port}"
    if args.dev_key_out:
        keys.save(args.dev_key_out, agent_client_id=AGENT_CLIENT, user_client_id=WEB_CLIENT,
                  resource=RESOURCE, url=url)
    store = ReviewStore(SqliteTable(args.tasks))
    if args.provider == "fake":
        provider: Any = NoteFake
    else:
        def provider() -> Any:
            from agentic_reporting.core.providers import get_provider
            return get_provider("bedrock-converse", args.model or DEFAULT_MODEL)
    worker = WorkerDeps(store=store, forecast_store=lambda: args.store, warehouse=lambda: args.db,
                        provider=provider)
    deps = Deps(store=store, dispatch=thread_dispatch(review, worker),
                signin=Signin(TokenVerifier(keys.issuer, AGENT_CLIENT, key_for=keys.key_for),
                              TokenVerifier(keys.issuer, WEB_CLIENT, key_for=keys.key_for), RESOURCE),
                token_url=f"{url}/no-token-endpoint-mint-with-devkeys", resource=RESOURCE,
                daily_cap=args.daily_cap)
    print(f"demand agent (local mode) at {url}; card: {url}/.well-known/agent-card.json")
    print(f"note: {args.provider}; tasks: {args.tasks}; key: {args.dev_key_out or 'not written'}")
    uvicorn.run(build_app(deps), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
