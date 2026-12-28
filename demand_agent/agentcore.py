"""The demand agent on Amazon Bedrock AgentCore Runtime: one container is the whole agent (a trial, ADR-0051).

    python -m demand_agent.agentcore        # what the container runs: port 9000, path /

On Lambda the agent is two functions: a front door that answers fast, and a worker started by it. Here
one container does both. AgentCore gives every session a private machine and keeps it while ``/ping``
says ``HealthyBusy``, so a review can go on after the answer was sent.

    caller --JSON-RPC, two tokens--> AgentCore (checks the agent's token) --> this server
                                                                              door (checks both tokens)
                                                                              review, on a thread

What AgentCore changes for the agent, and nothing else is different:

* it passes on ``POST /`` and the card only, so the card offers the JSON-RPC binding alone;
* it knows the agent's public address, and says it in ``AGENTCORE_RUNTIME_URL``;
* it asks ``GET /ping``. The answer says whether a review runs, and nothing about it.

The door still checks both tokens itself. AgentCore's own check of the first one is one lock more.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

import agentic_reporting.tracing as tracing
from demand_agent.app import ASGI, build_app
from demand_agent.config import Settings
from demand_agent.door import ADDRESS_KEY, answer
from demand_agent.events import log, short_error
from demand_agent.executor import Dispatch
from demand_agent.lambda_front import deps_from, worker_event

HOST, PORT = "0.0.0.0", 9000        # noqa: S104  the runtime reaches the container from outside it
PING = "/ping"
BINDINGS = ("JSONRPC",)


class Running:
    """How many reviews run in this machine now."""

    def __init__(self) -> None:
        self._count = 0
        self._lock = threading.Lock()

    def __enter__(self) -> None:
        with self._lock:
            self._count += 1

    def __exit__(self, *_: object) -> None:
        with self._lock:
            self._count -= 1

    @property
    def status(self) -> str:
        return "HealthyBusy" if self._count else "Healthy"


def thread_dispatch(run: Callable[[dict[str, Any]], Any], running: Running) -> Dispatch:
    """Start the review on a thread. It counts as running before the caller gets its answer, so the
    machine is never seen as idle in between."""
    def dispatch(task_id: str, trace_id: str) -> None:
        event = worker_event(task_id, trace_id)
        running.__enter__()

        def work() -> None:
            try:
                run(event)
            except Exception as error:  # noqa: BLE001  the worker writes a task's end itself; this is the rest
                log("worker_crashed", trace_id, task_id, error=short_error(error))
            finally:
                running.__exit__()
                tracing.flush()
        try:
            threading.Thread(target=work, name=f"review-{task_id[:8]}", daemon=True).start()
        except RuntimeError:
            running.__exit__()
            raise
    return dispatch


def on_agentcore(app: ASGI, running: Running, address: str = "") -> ASGI:
    """The agent's app, plus ``/ping`` and the public address."""
    async def serve(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == PING and scope["method"] == "GET":
            await answer(send, 200, {"status": running.status})
            return
        if address:
            scope[ADDRESS_KEY] = address
        await app(scope, receive, send)
    return serve


def build() -> ASGI:
    """Everything from the environment. Without its sign-in settings it does not start."""
    from demand_agent import worker
    running = Running()
    deps = deps_from(Settings.from_env(own_worker=True),
                     thread_dispatch(lambda event: worker.run_event(event, worker.cloud_deps()), running))
    deps.bindings = BINDINGS
    return on_agentcore(build_app(deps), running, os.environ.get("AGENTCORE_RUNTIME_URL", "").rstrip("/"))


def main() -> None:
    import uvicorn
    uvicorn.run(build(), host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
