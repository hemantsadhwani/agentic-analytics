"""The demand agent's front door (``demand_agent/door.py``, ADR-0036): every sign-in rule, both bindings.

Most rules are checked against the door alone, in front of a stub app that records what got
through (so these tests do not depend on the executor). The store-level promises (a refused
call writes nothing; no token is stored or logged) run against the whole app (``build_app``).

Operations and what each needs (the door's own table):

    open    SendMessage, no task id    review.request   a signed-in person
    sign    SendMessage on a task      review.sign      a demand planner, not the requester
    get     GetTask                    review.read      -
    list    ListTasks                  review.read      -
    cancel  CancelTask                 review.request   -
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from demand_helpers import (
    AGENT,
    ALL,
    PLANNER,
    RESOURCE,
    Kit,
    call,
    decision,
    message,
    ready_review,
    request_part,
    rpc,
    send,
)

from demand_agent.door import CARD_PATH, MAX_BODY, REALM, SCOPE_KEY, Door, answer
from demand_agent.taskstore import task_to_json

OPS = ("open", "sign", "get", "list", "cancel")
BINDINGS = ("jsonrpc", "rest")
NEED = {"open": "review.request", "sign": "review.sign", "get": "review.read",
        "list": "review.read", "cancel": "review.request"}
PERSON = {"open", "sign"}
TASK = "t-1"
EVERY = [(op, b) for op in OPS for b in BINDINGS]


class Stub:
    """Stands where the SDK's app stands: records who got through, answers 200."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, bytes]] = []

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        body = b""
        if scope["type"] == "http" and scope["method"] == "POST":
            body = (await receive()).get("body", b"")
        self.calls.append((scope.get(SCOPE_KEY), body))
        await answer(send, 200, {"ok": True})


@pytest.fixture
def kit() -> Kit:
    return Kit()


@pytest.fixture
def owners() -> dict[str, str]:
    return {TASK: "alice"}                      # alice asked for review t-1


@pytest.fixture
def stub() -> Stub:
    return Stub()


def door(kit: Kit, stub: Stub, owners: dict[str, str]) -> Door:
    return Door(stub, kit.signin, owners.get)


def shape(op: str, binding: str, task_id: str = TASK, key: str = "taskId",
          part: dict | None = None) -> tuple[str, str, dict | None]:
    """(method, path, JSON body) for one operation in one binding."""
    if op in ("open", "sign"):
        msg = message(request_part(), message_id=None) if op == "open" else \
            message(part or decision(), task_id=task_id, key=key)
        return ("POST", "/", rpc("SendMessage", {"message": msg})) if binding == "jsonrpc" \
            else ("POST", "/message:send", {"message": msg})
    if binding == "jsonrpc":
        method = {"get": "GetTask", "list": "ListTasks", "cancel": "CancelTask"}[op]
        return "POST", "/", rpc(method, {} if op == "list" else {"id": task_id})
    return {"get": ("GET", f"/tasks/{task_id}", None), "list": ("GET", "/tasks", None),
            "cancel": ("POST", f"/tasks/{task_id}:cancel", None)}[op]


def hit(app: Any, op: str, binding: str, headers: dict[str, str], **kw: Any):
    method, path, body = shape(op, binding, **kw)
    return send(app, method, path, headers=headers, json=body)


def good_user(kit: Kit, op: str) -> str:
    """A person who may do ``op``: bob, a planner who did not ask for t-1."""
    return kit.user("bob", PLANNER) if op == "sign" else kit.user("bob")


def refused(r, status: int, error: str) -> None:
    assert r.status_code == status, r.text
    assert r.json()["error"] == error
    assert set(r.json()) == {"error", "message"}


# --- the card --------------------------------------------------------------------------------

@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_the_card_needs_no_token(kit, stub, owners, method) -> None:
    r = send(door(kit, stub, owners), method, CARD_PATH)
    assert r.status_code == 200
    assert stub.calls == [(None, b"")]          # passed straight through, no caller attached


def test_the_real_card_is_served_with_no_token(kit) -> None:
    r = call(kit, "GET", CARD_PATH)
    assert r.status_code == 200 and r.json()["skills"][0]["id"] == "review-forecast"


# --- 401: the calling agent's token ------------------------------------------------------------

@pytest.mark.parametrize(("op", "binding"), EVERY)
def test_no_agent_token_is_401_with_a_bare_challenge(kit, stub, owners, op, binding) -> None:
    r = hit(door(kit, stub, owners), op, binding, kit.headers(agent=None, user=good_user(kit, op)))
    refused(r, 401, "unauthorized")
    assert r.headers["www-authenticate"] == REALM
    assert stub.calls == []


BAD_AGENT = {
    "bad signature": lambda k: k.keep(k.forger.agent_token(AGENT, [f"{RESOURCE}/{s}" for s in ALL])),
    "expired": lambda k: k.agent(ttl=-600),
    "wrong issuer": lambda k: k.agent(iss="https://other-issuer.invalid"),
    "another client id": lambda k: k.keep(k.keys.agent_token("someone-else",
                                                             [f"{RESOURCE}/{s}" for s in ALL])),
    "an id token": lambda k: k.agent(token_use="id"),
    "a user token": lambda k: k.user("alice", PLANNER),
    "not a token": lambda k: "not-a-jwt",
}


@pytest.mark.parametrize("bad", list(BAD_AGENT))
@pytest.mark.parametrize(("op", "binding"), EVERY)
def test_a_bad_agent_token_is_401_invalid_token(kit, stub, owners, op, binding, bad) -> None:
    r = hit(door(kit, stub, owners), op, binding,
            kit.headers(agent=BAD_AGENT[bad](kit), user=good_user(kit, op)))
    refused(r, 401, "unauthorized")
    assert r.headers["www-authenticate"] == f'{REALM}, error="invalid_token"'
    assert "expired" not in r.text and "signature" not in r.text   # never says which check failed
    assert stub.calls == []


# --- 403 missing_scope -----------------------------------------------------------------------

@pytest.mark.parametrize(("op", "binding"), EVERY)
def test_each_operation_needs_its_own_scope(kit, stub, owners, op, binding) -> None:
    lacking = kit.agent([s for s in ALL if s != NEED[op]])
    r = hit(door(kit, stub, owners), op, binding, kit.headers(agent=lacking, user=good_user(kit, op)))
    refused(r, 403, "missing_scope")
    assert f"{RESOURCE}/{NEED[op]}" in r.json()["message"]
    assert stub.calls == []


@pytest.mark.parametrize(("op", "binding"), EVERY)
def test_the_one_scope_an_operation_needs_is_enough(kit, stub, owners, op, binding) -> None:
    r = hit(door(kit, stub, owners), op, binding,
            kit.headers(agent=kit.agent([NEED[op]]), user=good_user(kit, op)))
    assert r.status_code == 200, r.text
    caller, _ = stub.calls[0]
    assert caller.agent == AGENT and caller.scopes == frozenset({NEED[op]})
    assert caller.user == ("bob" if op in PERSON else None)


def test_a_scope_of_another_resource_server_does_not_count(kit, stub, owners) -> None:
    other = kit.keep(kit.keys.agent_token(AGENT, ["other-res/review.request"]))
    refused(hit(door(kit, stub, owners), "open", "rest", kit.headers(agent=other)), 403,
            "missing_scope")


# --- 403 no_user -------------------------------------------------------------------------------

BAD_USER = {
    "no token": lambda k: None,
    "bad signature": lambda k: k.keep(k.forger.user_token("test-web", "bob", list(PLANNER))),
    "expired": lambda k: k.user("bob", PLANNER, ttl=-600),
    "an id token": lambda k: k.user("bob", PLANNER, token_use="id"),
    "the agent token": lambda k: k.agent(),
}


@pytest.mark.parametrize("bad", list(BAD_USER))
@pytest.mark.parametrize("binding", BINDINGS)
@pytest.mark.parametrize("op", ["open", "sign"])
def test_acting_for_a_person_needs_their_valid_token(kit, stub, owners, op, binding, bad) -> None:
    r = hit(door(kit, stub, owners), op, binding, kit.headers(user=BAD_USER[bad](kit)))
    refused(r, 403, "no_user")
    assert "www-authenticate" not in r.headers
    assert stub.calls == []


@pytest.mark.parametrize("binding", BINDINGS)
@pytest.mark.parametrize("op", ["get", "list", "cancel"])
def test_reading_and_canceling_need_no_person(kit, stub, owners, op, binding) -> None:
    r = hit(door(kit, stub, owners), op, binding, kit.headers(user=None))
    assert r.status_code == 200
    assert stub.calls[0][0].user is None


# --- a review the control tower asks for ----------------------------------------------------------

TOWER_SCOPE = "review.request.tower"


@pytest.mark.parametrize("binding", BINDINGS)
def test_the_tower_opens_a_review_without_a_person(kit, stub, owners, binding) -> None:
    r = hit(door(kit, stub, owners), "open", binding,
            kit.headers(agent=kit.agent([TOWER_SCOPE]), user=None))
    assert r.status_code == 200, r.text
    caller, _ = stub.calls[0]
    assert caller.user == "system:tower" and not caller.planner


@pytest.mark.parametrize("binding", BINDINGS)
@pytest.mark.parametrize("op", ["sign", "get", "list", "cancel"])
def test_the_towers_scope_does_nothing_else(kit, stub, owners, op, binding) -> None:
    r = hit(door(kit, stub, owners), op, binding,
            kit.headers(agent=kit.agent([TOWER_SCOPE]), user=good_user(kit, op)))
    refused(r, 403, "missing_scope")
    assert stub.calls == []


@pytest.mark.parametrize("binding", BINDINGS)
def test_a_person_is_never_opened_for_with_the_towers_scope(kit, stub, owners, binding) -> None:
    r = hit(door(kit, stub, owners), "open", binding, kit.headers(agent=kit.agent([TOWER_SCOPE])))
    refused(r, 403, "missing_scope")
    assert stub.calls == []


@pytest.mark.parametrize("bad", [name for name in BAD_USER if name != "no token"])
def test_a_bad_person_token_never_falls_back_to_the_tower(kit, stub, owners, bad) -> None:
    r = hit(door(kit, stub, owners), "open", "rest",
            kit.headers(agent=kit.agent([*ALL, TOWER_SCOPE]), user=BAD_USER[bad](kit)))
    refused(r, 403, "no_user")
    assert stub.calls == []


# --- 403 not_a_planner and four_eyes ---------------------------------------------------------

@pytest.mark.parametrize("binding", BINDINGS)
def test_only_a_demand_planner_may_sign(kit, stub, owners, binding) -> None:
    r = hit(door(kit, stub, owners), "sign", binding,
            kit.headers(user=kit.user("bob", ["analyst"])))
    refused(r, 403, "not_a_planner")
    assert stub.calls == []


@pytest.mark.parametrize("binding", BINDINGS)
def test_the_requester_may_not_sign_even_as_a_planner(kit, stub, owners, binding) -> None:
    r = hit(door(kit, stub, owners), "sign", binding, kit.headers(user=kit.user("alice", PLANNER)))
    refused(r, 403, "four_eyes")
    assert stub.calls == []


@pytest.mark.parametrize("binding", BINDINGS)
def test_a_planner_who_did_not_ask_gets_through_with_the_caller_attached(kit, stub, owners,
                                                                         binding) -> None:
    r = hit(door(kit, stub, owners), "sign", binding, kit.headers(user=kit.user("bob", PLANNER)))
    assert r.status_code == 200
    caller, body = stub.calls[0]
    assert caller.user == "bob" and caller.planner and caller.agent == AGENT
    assert json.loads(body)                    # the body the door read is replayed to the app


# --- the task id's two spellings -----------------------------------------------------------------

@pytest.mark.parametrize("binding", BINDINGS)
@pytest.mark.parametrize("key", ["taskId", "task_id"])
def test_both_spellings_of_the_task_id_make_a_sign(kit, stub, owners, key, binding) -> None:
    d = door(kit, stub, owners)
    refused(hit(d, "sign", binding, kit.headers(user=kit.user("bob")), key=key), 403,
            "not_a_planner")
    refused(hit(d, "sign", binding, kit.headers(agent=kit.agent(["review.request"]),
                                                user=kit.user("bob", PLANNER)), key=key),
            403, "missing_scope")
    refused(hit(d, "sign", binding, kit.headers(user=kit.user("alice", PLANNER)), key=key), 403,
            "four_eyes")
    assert stub.calls == []


def _two_ids(binding: str, first: Any, second: Any) -> tuple[str, str, dict]:
    msg = {**message(decision()), "taskId": first, "task_id": second}
    return ("POST", "/", rpc("SendMessage", {"message": msg})) if binding == "jsonrpc" \
        else ("POST", "/message:send", {"message": msg})


@pytest.mark.parametrize("binding", BINDINGS)
def test_both_spellings_with_different_values_is_400(kit, stub, owners, binding) -> None:
    # alice owns t-1 and may not sign it; naming t-2 too must not slip past the four-eyes check
    method, path, body = _two_ids(binding, "t-2", TASK)
    r = send(door(kit, stub, owners), method, path, json=body,
             headers=kit.headers(user=kit.user("alice", PLANNER)))
    refused(r, 400, "bad_request")
    assert stub.calls == []


@pytest.mark.parametrize("binding", BINDINGS)
def test_both_spellings_with_the_same_value_is_one_sign(kit, stub, owners, binding) -> None:
    method, path, body = _two_ids(binding, TASK, TASK)
    d = door(kit, stub, owners)
    refused(send(d, method, path, json=body, headers=kit.headers(user=kit.user("alice", PLANNER))),
            403, "four_eyes")
    assert send(d, method, path, json=body,
                headers=kit.headers(user=kit.user("bob", PLANNER))).status_code == 200


@pytest.mark.parametrize("binding", BINDINGS)
@pytest.mark.parametrize(("first", "second"), [(123, None), (["t-1"], None), (None, {"id": "t-1"}),
                                               (TASK, ["t-1"]), ([], TASK)])
def test_a_task_id_that_is_not_text_is_400_never_a_crash(kit, stub, owners, binding, first,
                                                         second) -> None:
    method, path, body = _two_ids(binding, first, second)
    refused(send(door(kit, stub, owners), method, path, json=body,
                 headers=kit.headers(user=kit.user("bob", PLANNER))), 400, "bad_request")
    assert stub.calls == []


@pytest.mark.parametrize("method", [["GetTask"], {"name": "GetTask"}, None, 5])
def test_a_json_rpc_method_that_is_not_text_is_400_never_a_crash(kit, stub, owners,
                                                                 method) -> None:
    r = send(door(kit, stub, owners), "POST", "/", headers=kit.headers(),
             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {"id": TASK}})
    refused(r, 400, "not_supported")
    assert stub.calls == []


# --- 404, 400, 413 ---------------------------------------------------------------------------

UNKNOWN = [("GET", "/"), ("PUT", "/"), ("GET", "/message:send"), ("POST", "/message:stream"),
           ("POST", "/tasks/t-1:subscribe"), ("GET", "/tasks/t-1:subscribe"),
           ("POST", "/tasks/t-1/pushNotificationConfigs"),
           ("GET", "/tasks/t-1/pushNotificationConfigs"), ("GET", "/extendedAgentCard"),
           ("DELETE", "/tasks/t-1"), ("GET", "/tasks/a/b"), ("POST", "/tasks"),
           ("POST", CARD_PATH), ("GET", "/admin"), ("GET", "/.well-known/agent.json")]


@pytest.mark.parametrize(("method", "path"), UNKNOWN)
def test_an_unknown_path_is_404_before_any_token_check(kit, stub, owners, method, path) -> None:
    r = send(door(kit, stub, owners), method, path)           # no token at all
    refused(r, 404, "not_found")
    assert "www-authenticate" not in r.headers
    assert stub.calls == []


RPC_NOT_OFFERED = ["SendStreamingMessage", "SubscribeToTask", "CreateTaskPushNotificationConfig",
                   "GetTaskPushNotificationConfig", "ListTaskPushNotificationConfigs",
                   "DeleteTaskPushNotificationConfig", "GetExtendedAgentCard", "NoSuchMethod"]


@pytest.mark.parametrize("method", RPC_NOT_OFFERED)
def test_methods_the_agent_does_not_offer_are_400_not_supported(kit, stub, owners, method) -> None:
    r = send(door(kit, stub, owners), "POST", "/", headers=kit.headers(),
             json=rpc(method, {"id": TASK}))
    refused(r, 400, "not_supported")
    assert stub.calls == []


def test_an_unoffered_method_without_a_token_is_still_401(kit, stub, owners) -> None:
    r = send(door(kit, stub, owners), "POST", "/", json=rpc("SendStreamingMessage", {}))
    refused(r, 401, "unauthorized")


@pytest.mark.parametrize(("path", "body"), [
    ("/", b"not json"), ("/", b"[1, 2]"), ("/", b""),
    ("/", json.dumps(rpc("SendMessage", {})).encode()),
    ("/", json.dumps(rpc("SendMessage", {"message": "text"})).encode()),
    ("/message:send", b"{}"), ("/message:send", b'{"message": [1]}'), ("/message:send", b"nul"),
])
def test_a_body_the_door_cannot_read_is_400(kit, stub, owners, path, body) -> None:
    r = send(door(kit, stub, owners), "POST", path, headers=kit.headers(), content=body)
    refused(r, 400, "bad_request")
    assert stub.calls == []


@pytest.mark.parametrize("path", ["/", "/message:send", f"/tasks/{TASK}:cancel"])
def test_a_body_over_the_limit_is_413(kit, stub, owners, path) -> None:
    r = send(door(kit, stub, owners), "POST", path, headers=kit.headers(),
             content=b"x" * (MAX_BODY + 1))
    refused(r, 413, "too_large")
    assert stub.calls == []


def test_a_body_at_the_limit_is_read(kit, stub, owners) -> None:
    body = json.dumps({"message": message(request_part())}).encode()
    body += b" " * (MAX_BODY - len(body))
    assert len(body) == MAX_BODY
    r = send(door(kit, stub, owners), "POST", "/message:send", headers=kit.headers(), content=body)
    assert r.status_code == 200 and stub.calls[0][1] == body


def test_a_body_over_the_limit_without_a_token_is_401_and_never_read(kit, stub, owners) -> None:
    r = send(door(kit, stub, owners), "POST", "/", content=b"x" * (MAX_BODY + 1))
    refused(r, 401, "unauthorized")


def test_the_door_passes_other_traffic_through(kit, owners) -> None:
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    import asyncio
    asyncio.run(Door(inner, kit.signin, owners.get)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


# --- the whole app: a refused call writes nothing ------------------------------------------------

def test_a_refused_call_changes_nothing_in_the_store(kit) -> None:
    task_id = ready_review(kit, requester="alice")
    before, sent = kit.snapshot(), list(kit.dispatched)
    planner_bob, analyst_bob = kit.user("bob", PLANNER), kit.user("bob")
    attempts = [
        # (method, path, headers, json, status, error)
        ("POST", "/message:send", kit.headers(agent=None), {"message": message(request_part(
            "Bikes", "2013-07"))}, 401, "unauthorized"),
        ("POST", "/", kit.headers(agent=kit.agent(["review.read"])), rpc("SendMessage", {
            "message": message(request_part("Bikes", "2013-07"))}), 403, "missing_scope"),
        ("POST", "/message:send", kit.headers(user=None), {"message": message(request_part(
            "Bikes", "2013-07"))}, 403, "no_user"),
        ("POST", "/message:send", kit.headers(user=analyst_bob), {"message": message(
            decision(), task_id=task_id)}, 403, "not_a_planner"),
        ("POST", "/", kit.headers(user=kit.user("alice", PLANNER)), rpc("SendMessage", {
            "message": message(decision(), task_id=task_id, key="task_id")}), 403, "four_eyes"),
        ("POST", f"/tasks/{task_id}:cancel", kit.headers(agent=kit.agent(["review.read"])), None,
         403, "missing_scope"),
        ("POST", "/", kit.headers(user=planner_bob), rpc("CancelTask", {"id": task_id}) | {
            "method": "SubscribeToTask"}, 400, "not_supported"),
        ("POST", "/message:send", kit.headers(), None, 400, "bad_request"),
        ("DELETE", f"/tasks/{task_id}", kit.headers(), None, 404, "not_found"),
    ]
    for method, path, headers, body, status, error in attempts:
        r = call(kit, method, path, headers=headers, json=body)
        assert (r.status_code, r.json().get("error")) == (status, error), (path, r.text)
    big = call(kit, "POST", "/message:send", headers=kit.headers(), content=b"x" * (MAX_BODY + 1))
    assert big.status_code == 413
    assert kit.snapshot() == before
    assert kit.dispatched == sent


def test_after_refusals_a_planner_who_did_not_ask_completes_the_review(kit) -> None:
    task_id = ready_review(kit, requester="alice")
    refused(call(kit, "POST", "/message:send", headers=kit.headers(user=kit.user("alice", PLANNER)),
                 json={"message": message(decision(), task_id=task_id)}), 403, "four_eyes")
    r = call(kit, "POST", "/message:send", headers=kit.headers(user=kit.user("bob", PLANNER)),
             json={"message": message(decision("approve", "Seen."), task_id=task_id)})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    art = next(a for a in task["artifacts"] if a["artifactId"] == "forecast-review")
    so = art["parts"][0]["data"]["signOff"]
    assert so["decision"] == "approve" and so["by"] == "bob" and so["comment"] == "Seen."


# --- tokens never leave the door -------------------------------------------------------------

def test_no_token_is_logged_or_stored(kit, capsys, caplog) -> None:
    import logging
    caplog.set_level(logging.DEBUG)
    task_id = ready_review(kit, requester="alice")
    rest_id = None
    for binding in BINDINGS:
        method, path, body = shape("open", binding)
        body = json.loads(json.dumps(body).replace("2013-06", "2013-08" if binding == "rest"
                                                   else "2013-09"))
        r = call(kit, method, path, headers=kit.headers(), json=body)
        assert r.status_code == 200
        if binding == "rest":
            rest_id = r.json()["task"]["id"]
    for op in ("get", "list"):
        for binding in BINDINGS:
            assert call(kit, *shape(op, binding, task_id=task_id)[:2], headers=kit.headers(),
                        json=shape(op, binding, task_id=task_id)[2]).status_code == 200
    call(kit, "POST", "/", headers=kit.headers(agent=kit.agent(ttl=-600)), json=rpc("ListTasks", {}))
    call(kit, "POST", "/message:send", headers=kit.headers(user=kit.user("alice", PLANNER)),
         json={"message": message(decision(), task_id=task_id)})
    call(kit, "POST", "/message:send", headers=kit.headers(user=kit.user("bob", PLANNER)),
         json={"message": message(decision(), task_id=task_id)})
    call(kit, "POST", f"/tasks/{rest_id}:cancel", headers=kit.headers())
    out = capsys.readouterr()
    logged = out.out + out.err + caplog.text
    assert '"event": "demand_refused"' in out.out and '"event": "demand_opened"' in out.out
    stored = "".join(task_to_json(kit.store.load(e[0])) for e in kit.snapshot())
    assert len(kit.minted) > 10
    for token in kit.minted:
        signature = token.rsplit(".", 1)[-1]
        assert signature not in logged, "a token reached a log line"
        assert signature not in stored, "a token reached the task store"
    assert "Bearer" not in logged and "Bearer" not in stored
    for line in out.out.splitlines():
        if line.startswith("{"):
            assert not {"authorization", "x-user-authorization", "headers"} & set(json.loads(line))


# --- the Host header -------------------------------------------------------------------------

def test_the_door_takes_the_address_from_the_request_and_does_not_rewrite_host(kit) -> None:
    """Behind uvicorn (local mode) the Host header is the address; on Lambda the front
    replaces it with the function URL's own domain first (tests/demand_agent/test_demand_lambda.py)."""
    r = call(kit, "GET", CARD_PATH, headers={"Host": "other.test:8770"})
    assert {i["url"] for i in r.json()["supportedInterfaces"]} == {"http://other.test:8770"}
    seen = []

    async def inner(scope, receive, send):
        seen.append(dict(scope["headers"])[b"host"])
        await answer(send, 200, {})

    send(Door(inner, kit.signin, {}.get), "GET", "/tasks", headers={**kit.headers(),
                                                                   "Host": "caller.test"})
    assert seen == [b"caller.test"]
