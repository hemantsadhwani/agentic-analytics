"""Shared by the tests of the action agent: ready cases, a fake Jira, and the desk's surroundings."""

from __future__ import annotations

import json
import re
import sys
import threading
import types
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx2

from agentic_reporting.agents.action.jira_client import JiraAccount, JiraClient
from agentic_reporting.agents.action.tickets_jira import JiraTickets
from agentic_reporting.core.store import PutOptions
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.workflows.tower.records import (
    PATHS,
    Case,
    ClearPart,
    Decision,
    Finding,
    ProposedAction,
    Replay,
    Review,
    RuleResult,
    open_case,
)
from agentic_reporting.workflows.tower.sighting import RangeMiss

NOW = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)
ASHA, RAVI = "u:asha", "u:ravi"
EMAIL, TOKEN = "bot@example.com", "jira-token-value-123"
ACCOUNT = JiraAccount(site="https://example.atlassian.net", project="SCT", email=EMAIL, token=TOKEN)
PRODUCT = "https://product.example"
TITLE = "Bikes in Germany sold 18% under forecast in June 2013"
BODY = "The forecast was 200 units, and 164 were sold. Please check what changed there."


class Clock:
    """A clock that a test moves by hand."""

    def __init__(self) -> None:
        self.now = NOW.timestamp()

    def __call__(self) -> float:
        return self.now


def case_at(step: str, *, replay_of: str = "", **miss: Any) -> Case:
    """A case that has reached ``step``: Bikes in Germany, June 2013, 18% under forecast."""
    usual = {"series": "Bikes|Germany", "month": "2013-06", "forecast": 200, "actual": 164}
    sighting = RangeMiss(**{**usual, **miss})
    replay = Replay(run="r-1", owner=replay_of) if replay_of else None
    case = open_case(sighting, trace_id="trace-0001", release="release-abc1234", opened_at=NOW, replay=replay)
    finding = Finding(sentences=["Resellers hold most of it."], region="Germany",
                      clear_part=ClearPart(split="channel", part="Reseller", share_pct=91.4))
    action = ProposedAction(kind="sales_change", owner="sales-manager/germany", title=TITLE, body=BODY,
                            facts=case.facts, model="google.gemma-3-12b-it", prompt_hash="9f2c41d07a3b")
    left = {"investigate": {"finding": finding},
            "review": {"review": Review(review_id="review-1", verdict="watch")},
            "propose": {"action": action}, "rules": {"rules": [RuleResult(rule="safe_text", passed=True)]}}
    path = PATHS[case.kind]
    for then in path[1:path.index(step) + 1]:
        case = case.changed(status=then, **left.get(case.status, {}))
    return case


def yes(by: str = ASHA, **edit: Any) -> Decision:
    """An approval, or an edit when new words are given."""
    if edit:
        return Decision(decision="edit", reason="wording", by=by, at=NOW, **edit)
    return Decision(decision="approve", by=by, at=NOW)


def approved(case: Case, **edit: Any) -> Case:
    """The waiting ``case`` after its owner, or Asha, said yes."""
    return case.changed(decision=yes(case.owner if case.replay else ASHA, **edit))


# --- the desk's surroundings: the tower's store and runs, and the feedback ---------------------------------

class Office:
    """The state in memory, and note-taking stand-ins for the parts that are not under test here."""

    def __init__(self, patch: Any) -> None:
        from agentic_reporting.agents.action import desk
        from agentic_reporting.core import feedback
        from agentic_reporting.workflows.tower import store
        self.state, self.started, self.feedback, self.now = MemoryStore(), [], {}, NOW
        runs = types.ModuleType("agentic_reporting.workflows.tower.runs")
        runs.start_act_run = self.started.append
        patch.setitem(sys.modules, runs.__name__, runs)
        patch.setattr(desk, "_state", lambda: self.state)
        patch.setattr(desk, "_now", lambda: self.now)
        patch.setattr(feedback, "record", lambda signal: self.feedback.setdefault(signal.id, signal))
        patch.setattr(store, "read", self.read)
        patch.setattr(store, "save", self.save)
        patch.setattr(store, "cases_of", self.cases_of)

    def keep(self, case: Case) -> Case:
        """Put a case where the desk finds it."""
        self.save(self.state, case)
        return case

    def wait(self, minutes: int) -> None:
        """Let time pass."""
        self.now += timedelta(minutes=minutes)

    def save(self, state: MemoryStore, case: Case) -> None:
        state.put(case.owner, "tower_case", case.id, case.body(), PutOptions())

    def read(self, state: MemoryStore, owner: str, case_id: str) -> Case | None:
        body = state.get(owner, "tower_case", case_id)
        return Case.model_validate(body) if body else None

    def cases_of(self, state: MemoryStore, owner: str) -> list[Case]:
        return [Case.model_validate(body) for _, body in state.query(owner, "tower_case")]


# --- a small Jira ----------------------------------------------------------------------------------------

class FakeJira:
    """A Jira on this computer: issues in a dict, the four addresses we call, and faults on demand."""

    def __init__(self) -> None:
        self.issues: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.signed_in: set[str] = set()
        self.faults: list[int | str] = []         # an HTTP status, or "die after creating"
        self.url = ""

    def answer(self, method: str, path: str, query: str,
               body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        """The status and the JSON; None: the line goes dead."""
        self.calls.append(f"{method} {path}")
        fault = self.faults.pop(0) if self.faults and method == "POST" else None
        if isinstance(fault, int):
            return fault, {"errors": {"summary": "secret words"}}
        if method == "POST":
            key = f"SCT-{len(self.issues) + 1}"
            self.issues[key] = {**body["fields"], "status": {"statusCategory": {"key": "new"}}}
            return None if fault else (201, {"id": "1", "key": key})
        if path.endswith("/search/jql"):
            label = re.search(r'labels = "([^"]+)"', query).group(1)
            found = [key for key, issue in self.issues.items() if label in issue["labels"]]
            return 200, {"issues": [{"key": key} for key in found]}
        if path.endswith("/project/SCT"):
            return 200, {"key": "SCT"}
        issue = self.issues.get(path.rpartition("/")[2])
        return (200, {"fields": issue}) if issue else (404, {"errorMessages": ["no such issue"]})

    def close(self, key: str, *labels: str) -> None:
        """A person closes the issue in Jira and sets labels."""
        self.issues[key]["status"] = {"statusCategory": {"key": "done"}}
        self.issues[key]["labels"] += labels


@contextmanager
def running_jira() -> Iterator[FakeJira]:
    """A ``FakeJira`` behind a real HTTP server on 127.0.0.1."""
    jira = FakeJira()

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            from urllib.parse import unquote_plus
            jira.signed_in.add(self.headers.get("authorization", ""))
            path, _, query = self.path.partition("?")
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            answer = jira.answer(self.command, path, unquote_plus(query), body)
            if answer is None:
                self.close_connection = True
                return
            data = json.dumps(answer[1]).encode()
            self.send_response(answer[0])
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _serve  # noqa: N815  the names http.server looks for

        def log_message(self, *_: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    jira.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield jira
    finally:
        server.shutdown()
        server.server_close()


class _ToFakeJira(httpx2.HTTPTransport):
    """Sends what is meant for ``example.atlassian.net`` to the fake on this computer."""

    def __init__(self, url: str) -> None:
        super().__init__()
        self.target = httpx2.URL(url)

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        request.url = request.url.copy_with(scheme="http", host=self.target.host, port=self.target.port)
        return super().handle_request(request)


def client_of(jira: FakeJira) -> JiraClient:
    """Our Jira client, connected to the fake; it never really waits."""
    http = httpx2.Client(transport=_ToFakeJira(jira.url), timeout=5)
    return JiraClient(ACCOUNT, http, pause=lambda _: None)


def jira_store(jira: FakeJira) -> JiraTickets:
    """The Jira store over the fake."""
    return JiraTickets(client_of(jira), PRODUCT)


# --- the tickets function behind its signed address -----------------------------------------------------

class FunctionUrl:
    """The client's HTTP way to the tickets function, with the hop to AWS replaced by a direct call to the
    handler. ``signed_by`` sets the ARN that AWS would name as the caller."""

    def __init__(self, patch: Any) -> None:
        import httpx2
        from botocore.credentials import Credentials

        from agentic_reporting.agents.action import tickets_client
        self.seen: list[dict[str, Any]] = []
        self.arn: object = None
        signature = tickets_client.SigV4(credentials=Credentials("AKIDEXAMPLE", "secret"))
        real_client = httpx2.AsyncClient
        patch.setattr(tickets_client, "SigV4", lambda: signature)
        patch.setattr(tickets_client.httpx2, "AsyncClient", lambda **options: real_client(
            **options, transport=httpx2.MockTransport(self._answer)))
        patch.setenv("TICKETS_MCP_URL", "https://abc.lambda-url.ap-south-1.on.aws/mcp")

    def signed_by(self, arn: object) -> None:
        """From now on this caller signs."""
        self.arn = arn

    async def _answer(self, sent: Any) -> Any:
        import anyio
        import httpx2
        from test_cloud_dev import to_event

        from agentic_reporting.agents.action import tickets_lambda
        event = to_event(sent)
        event["requestContext"]["authorizer"] = {"iam": {"accountId": "111122223333", "userArn": self.arn}}
        self.seen.append(event)
        reply = await anyio.to_thread.run_sync(tickets_lambda.handler, event)
        return httpx2.Response(reply["statusCode"], headers=reply["headers"], content=reply["body"].encode())
