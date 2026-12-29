"""A client we did not write: the official A2A SDK's own client drives a whole review (ADR-0036).

The sales assistant calls the agent with plain HTTP (tests/demand_agent/test_demand_interop.py). This file
proves the other half of "any A2A client can use it": the SDK's ``ClientFactory`` reads the
public card, picks a binding from it, and opens, reads and signs a review with nothing from us
but the two tokens and the typed parts. Once per binding the card offers (JSON-RPC, HTTP+JSON).

The agent runs in this process behind ``httpx.ASGITransport``; the worker's result is written
by the test (the worker itself: tests/demand_agent/test_demand_worker.py).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")
httpx = pytest.importorskip("httpx")

from a2a.client import ClientCallContext, ClientConfig, ClientFactory  # noqa: E402
from a2a.helpers.proto_helpers import new_data_message  # noqa: E402
from a2a.types import (  # noqa: E402
    GetTaskRequest,
    Role,
    SendMessageConfiguration,
    SendMessageRequest,
    TaskState,
    TaskStatus,
)
from google.protobuf.json_format import MessageToDict  # noqa: E402
from test_demand_review_fake import VERDICT  # noqa: E402

from agentic_reporting.core.tokens import TokenVerifier  # noqa: E402
from demand_agent.app import Deps, build_app  # noqa: E402
from demand_agent.contracts import ReviewVerdict, to_wire  # noqa: E402
from demand_agent.devkeys import DevKeys  # noqa: E402
from demand_agent.door import Signin  # noqa: E402
from demand_agent.parts import agent_message, verdict_artifact  # noqa: E402
from demand_agent.taskstore import ReviewStore, SqliteTable  # noqa: E402

S = TaskState
BASE = "http://agent.test"
AGENT_CLIENT, WEB_CLIENT, RESOURCE = "another-teams-agent", "web", "aref-test-demand"
ASHA, RAVI = "asha-sub", "ravi-sub"


def worker_writes_a_verdict(store: ReviewStore, task_id: str) -> None:
    t = store.load(task_id)
    t.artifacts.append(verdict_artifact(ReviewVerdict.model_validate(VERDICT(task_id, ASHA))))
    t.status.CopyFrom(TaskStatus(state=S.TASK_STATE_INPUT_REQUIRED))
    t.status.message.CopyFrom(agent_message(t.id, t.context_id, text="The review is ready."))
    assert store.move(t)


async def lifecycle(binding: str) -> dict[str, Any]:
    keys = DevKeys()
    store = ReviewStore(SqliteTable(":memory:"))
    handed: list[str] = []
    signin = Signin(TokenVerifier(keys.issuer, AGENT_CLIENT, key_for=keys.key_for),
                    TokenVerifier(keys.issuer, WEB_CLIENT, key_for=keys.key_for), RESOURCE)
    app = build_app(Deps(store=store, dispatch=lambda task_id, trace: handed.append(task_id),
                         signin=signin, token_url=f"{BASE}/token", resource=RESOURCE))

    def call(scope: str, user: str | None = None, *groups: str) -> ClientCallContext:
        agent = keys.agent_token(AGENT_CLIENT, [f"{RESOURCE}/review.{scope}"])
        headers = {"Authorization": f"Bearer {agent}"}
        if user:
            headers["X-User-Authorization"] = "Bearer " + keys.user_token(WEB_CLIENT, user, list(groups))
        return ClientCallContext(service_parameters=headers)

    out: dict[str, Any] = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http:
        config = ClientConfig(streaming=False, polling=True, httpx_client=http,
                              supported_protocol_bindings=[binding])
        client = await ClientFactory(config).create_from_url(BASE)      # reads the public card

        async def send(data: dict[str, Any], ctx: ClientCallContext, task_id: str | None = None,
                       wait: bool = False) -> dict[str, Any]:
            message = new_data_message(to_wire(data), role=Role.ROLE_USER, task_id=task_id)
            request = SendMessageRequest(message=message, configuration=SendMessageConfiguration(
                return_immediately=not wait))
            last = None
            async for event in client.send_message(request, context=ctx):
                last = event
            return MessageToDict(last)

        opened = await send({"kind": "forecast_review_request", "version": 1, "series_id": "total",
                             "period": "2013-06", "trace_id": uuid.uuid4().hex}, call("request", ASHA))
        task_id = opened["task"]["id"]
        out["opened"] = opened["task"]["status"]["state"]
        out["handed"] = handed == [task_id]

        worker_writes_a_verdict(store, task_id)
        read = MessageToDict(await client.get_task(GetTaskRequest(id=task_id), context=call("read")))
        out["read"] = read["status"]["state"]
        out["verdict"] = read["artifacts"][0]["parts"][0]["data"]["verdict"]

        signed = await send({"kind": "planner_decision", "version": 1, "decision": "approve",
                             "comment": "Seen."}, call("sign", RAVI, "demand-planner"),
                            task_id=task_id, wait=True)
        out["signed"] = signed["task"]["status"]["state"]
        out["by"] = signed["task"]["artifacts"][0]["parts"][0]["data"]["signOff"]["by"]
    return out


@pytest.mark.parametrize("binding", ["JSONRPC", "HTTP+JSON"])
def test_the_official_sdk_client_opens_reads_and_signs_a_review(binding: str) -> None:
    assert asyncio.run(lifecycle(binding)) == {
        "opened": "TASK_STATE_SUBMITTED", "handed": True,
        "read": "TASK_STATE_INPUT_REQUIRED", "verdict": "watch",
        "signed": "TASK_STATE_COMPLETED", "by": RAVI}
