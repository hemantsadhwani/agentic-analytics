"""Conformance mode: the same app for the official A2A conformance kit (a2a-tck). Local only.

    python -m demand_agent.conformance --port 8765
    # then, in the kit: pytest tests/compatibility/ --sut-host=http://127.0.0.1:8765

The kit drives a server by ``messageId`` prefixes (``tck-complete-task``, ``tck-input-required``,
``tck-reject-task``, ``tck-artifact-*``, ``tck-message-response``) and expects the result
inside the SendMessage call. It cannot send sign-in headers. So two things change, and
nothing else: the same card, routes, request handler, store class and serialisation run, but

* the front door is replaced by a fixed test identity (a demand planner, every scope), and
* the executor answers the kit's prefixes at once (the reference SUT's behaviours, from the
  kit's ``sut/a2a-python/sut_agent.py``, minus streaming, which this agent does not offer).

A second run, ``--real-skill``, keeps the real executor, request handler, rules and worker and
replaces only the door (the kit cannot sign in):

    python -m demand_agent.conformance --port 8766 --real-skill \\
        --db samples/adventureworks.sqlite --store forecasting/out/forecast_store.sqlite

There the kit's messages are not forecast review requests, so the skill refuses them
(``bad_request``), by design. That run shows what holds for the real skill (the card, the
errors, reading, listing, cancel, the wire format) and names what the kit cannot reach.

It refuses to run inside AWS Lambda, and no Lambda handler imports it
(``tests/demand_agent/test_demand_boundary.py``).
"""

from __future__ import annotations

import argparse
from typing import Any

from a2a.helpers.proto_helpers import new_task_from_user_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import Part
from a2a.utils.errors import A2AError
from google.protobuf.json_format import ParseDict
from google.protobuf.struct_pb2 import Value

from demand_agent.app import ASGI, Deps, build_app
from demand_agent.card import BASE_URL
from demand_agent.config import refuse_in_lambda
from demand_agent.contracts import PLANNER_GROUP, SCOPES
from demand_agent.door import SCOPE_KEY, Caller, base_url
from demand_agent.taskstore import ReviewStore, SqliteTable

refuse_in_lambda("demand_agent.conformance")

TEST_CALLER = Caller(agent="conformance-kit", scopes=frozenset(SCOPES), user="conformance-user",
                     groups=frozenset({PLANNER_GROUP}))


class FixedIdentity:
    """Stands where the door stands: every request is the test caller. Local only."""

    def __init__(self, app: ASGI) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            BASE_URL.set(base_url(scope))
            scope[SCOPE_KEY] = TEST_CALLER
        await self.app(scope, receive, send)


def kit_artifact(message_id: str) -> Part | None:
    """The artifact the kit asks for by its ``tck-artifact-*`` prefix; None for any other message."""
    if message_id.startswith("tck-artifact-file-url"):
        return Part(url="https://example.com/output.txt", media_type="text/plain",
                    filename="output.txt")
    if message_id.startswith("tck-artifact-text"):
        return Part(text="Generated text content")
    if message_id.startswith("tck-artifact-file"):
        return Part(raw=b"tck", media_type="text/plain", filename="output.txt")
    if message_id.startswith("tck-artifact-data"):
        return Part(data=ParseDict({"key": "value", "count": 42}, Value()))
    return None


class ConformanceExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        message = context.message
        if message is None:
            await updater.complete(updater.new_agent_message([Part(text="No message provided")]))
            return
        message_id = message.message_id
        if message_id.startswith("tck-message-response"):
            await event_queue.enqueue_event(
                updater.new_agent_message([Part(text="Direct message response")]))
            return
        if context.current_task is None:
            await event_queue.enqueue_event(new_task_from_user_message(message))
        if message_id.startswith("tck-reject-task"):
            raise A2AError("rejected")
        if message_id.startswith("tck-input-required"):
            await updater.requires_input()
            return
        if message_id.startswith("tck-complete-task"):
            await updater.complete(updater.new_agent_message([Part(text="Hello from TCK")]))
            return
        artifact = kit_artifact(message_id)
        if artifact is not None:
            await updater.add_artifact(parts=[artifact])
            await updater.complete()
            return
        await updater.complete(
            updater.new_agent_message([Part(text=f"Unhandled messageId prefix: {message_id}")]))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def _no_worker(task_id: str, trace_id: str) -> None:
    raise RuntimeError("conformance mode starts no worker")


def build_conformance_app() -> ASGI:
    deps = Deps(store=ReviewStore(SqliteTable(":memory:")), dispatch=_no_worker, signin=None,
                token_url="http://localhost/no-token-endpoint", resource="conformance")
    return build_app(deps, executor=ConformanceExecutor(), outer=FixedIdentity,
                     check_decisions=False)


def build_real_skill_app(db: Any, forecast_store: Any) -> ASGI:
    """The real skill behind the fixed identity: everything of local mode except the door."""
    from demand_agent.__main__ import thread_dispatch
    from demand_agent.note import NoteFake
    from demand_agent.worker import WorkerDeps, review

    store = ReviewStore(SqliteTable(":memory:"))
    worker = WorkerDeps(store=store, forecast_store=lambda: forecast_store, warehouse=lambda: db,
                        provider=NoteFake)
    deps = Deps(store=store, dispatch=thread_dispatch(review, worker), signin=None,
                token_url="http://localhost/no-token-endpoint", resource="conformance")
    return build_app(deps, outer=FixedIdentity)


def main(argv: list[str] | None = None) -> int:
    from pathlib import Path

    ap = argparse.ArgumentParser(prog="python -m demand_agent.conformance")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--real-skill", action="store_true",
                    help="the real executor and worker behind the fixed identity (needs --db, --store)")
    ap.add_argument("--db", type=Path, help="the warehouse SQLite file (with --real-skill)")
    ap.add_argument("--store", type=Path, help="the forecast store SQLite file (with --real-skill)")
    args = ap.parse_args(argv)
    if args.real_skill and not (args.db and args.db.is_file() and args.store and args.store.is_file()):
        ap.error("--real-skill needs --db and --store, both existing files")
    import uvicorn
    app = build_real_skill_app(args.db, args.store) if args.real_skill else build_conformance_app()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
