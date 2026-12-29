"""Opening a ticket after a yes: one case, one ticket, in the built-in store or in Jira (a fake one here)."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator

import pytest
from action_helpers import (
    ASHA,
    BODY,
    EMAIL,
    TITLE,
    TOKEN,
    Clock,
    FakeJira,
    FunctionUrl,
    approved,
    case_at,
    client_of,
    jira_store,
    running_jira,
)

pytest.importorskip("mcp")

from agentic_reporting.agents.action import jira_check, jira_client, tickets_client, tickets_lambda  # noqa: E402
from agentic_reporting.agents.action.act import act  # noqa: E402
from agentic_reporting.agents.action.rules import Today  # noqa: E402
from agentic_reporting.agents.action.ticket_items import BUSY_SECONDS, StoreChoice, TicketItems  # noqa: E402
from agentic_reporting.agents.action.ticket_opening import TicketOpening  # noqa: E402
from agentic_reporting.agents.action.tickets_client import TicketsOverMcp, tickets_from_env  # noqa: E402
from agentic_reporting.agents.action.tickets_contract import (  # noqa: E402
    TOOLS,
    NothingOpened,
    OpenTicketIn,
    TicketState,
    TicketsUnavailable,
)
from agentic_reporting.agents.action.tickets_server import (  # noqa: E402
    IN_PROCESS,
    Asker,
    build_server,
    run_tool,
    tool_definitions,
)
from agentic_reporting.core import tracing  # noqa: E402
from agentic_reporting.core.store.memory import MemoryStore  # noqa: E402

GOOD_SECRET = {"site": "https://example.atlassian.net", "email": EMAIL, "token": TOKEN, "project": "SCT"}


@pytest.fixture
def jira() -> Iterator[FakeJira]:
    with running_jira() as fake:
        yield fake


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def items(clock: Clock) -> TicketItems:
    return TicketItems(MemoryStore(clock), clock)


def over_mcp(opening: TicketOpening) -> TicketsOverMcp:
    """The stores behind the real MCP server and the real MCP client, in process."""
    server = build_server(opening, IN_PROCESS)
    return TicketsOverMcp(lambda seconds: server)


def request(number: int = 0, title: str = TITLE) -> OpenTicketIn:
    case = f"C-{number:010x}"
    return OpenTicketIn(case_id=case, kind="sales_change", owner="sales-manager/germany", title=title,
                        body=BODY, idempotency_key=case)


# --- act: only after a yes --------------------------------------------------------------------------

def test_a_yes_opens_the_ticket_and_closes_the_case(items: TicketItems) -> None:
    case = act(approved(case_at("wait_for_person")), over_mcp(TicketOpening(items)))
    assert (case.status, case.closed_as) == ("close", "ticket_opened")
    assert (case.ticket.id, case.ticket.backend) == (f"T-{case.id[2:]}", "builtin")
    assert case.ticket.url == f"/cases/{case.id}"
    assert items.today() == Today(tickets=1)


def test_without_a_yes_nothing_is_opened(items: TicketItems) -> None:
    with pytest.raises(ValueError, match="yes"):
        act(case_at("wait_for_person"), over_mcp(TicketOpening(items)))
    assert items.today().tickets == 0


def test_the_persons_words_are_sent_where_they_edited(items: TicketItems) -> None:
    case = act(approved(case_at("wait_for_person"), edited_title="Bikes, Germany, June 2013"),
               over_mcp(TicketOpening(items)))
    sent = items.ticket(case.ticket.id).request
    assert (sent.title, sent.body) == ("Bikes, Germany, June 2013", BODY)


def test_acting_twice_opens_one_ticket(items: TicketItems, jira: FakeJira) -> None:
    waiting, tickets = approved(case_at("wait_for_person")), over_mcp(TicketOpening(items, jira_store(jira)))
    first = act(waiting, tickets)
    assert act(waiting, tickets) == first == act(first, tickets)
    assert list(jira.issues) == ["SCT-1"] and items.today().tickets == 1


# --- Jira -------------------------------------------------------------------------------------------

def test_a_live_ticket_in_jira(items: TicketItems, jira: FakeJira) -> None:
    case = act(approved(case_at("wait_for_person")), over_mcp(TicketOpening(items, jira_store(jira))))
    assert (case.ticket.backend, case.ticket.id) == ("jira", "SCT-1")
    assert case.ticket.url == "https://example.atlassian.net/browse/SCT-1"
    issue = jira.issues["SCT-1"]
    assert issue["project"] == {"key": "SCT"} and issue["issuetype"] == {"name": "Task"}
    assert (issue["summary"], issue["labels"]) == (TITLE, [f"case-{case.id}"])
    text = json.dumps(issue["description"])
    assert issue["description"]["type"] == "doc" and issue["description"]["version"] == 1
    assert BODY in text and f"https://product.example/cases/{case.id}" in text


def test_the_ticket_of_a_replay_is_marked_in_jira(items: TicketItems, jira: FakeJira) -> None:
    case = act(approved(case_at("wait_for_person", replay_of=ASHA)),
               over_mcp(TicketOpening(items, jira_store(jira))))
    issue = jira.issues[case.ticket.id]
    assert issue["summary"] == f"[Replay] {TITLE}"
    assert issue["labels"] == [f"case-{case.id}", "replay"]


def test_from_the_sixth_ticket_of_a_day_on_the_built_in_store_is_used_and_says_why(
        items: TicketItems, jira: FakeJira, clock: Clock) -> None:
    opening = TicketOpening(items, jira_store(jira))
    opened = [opening.open(request(n)) for n in range(21)]
    assert [ticket.backend for ticket in opened] == ["jira"] * 5 + ["builtin"] * 16
    said = "Jira's limit of 5 tickets a day was reached, so the built-in store was used."
    assert [ticket.note for ticket in opened] == [""] * 5 + [said] * 16
    assert items.today() == Today(tickets=21) and len(jira.issues) == 5
    clock.now += 86400
    assert opening.open(request(30)).backend == "jira"


def test_the_case_and_the_ticket_say_that_jiras_limit_was_reached(items: TicketItems, jira: FakeJira) -> None:
    opening = TicketOpening(items, jira_store(jira))
    for number in range(5):
        opening.open(request(number))
    case = act(approved(case_at("wait_for_person")), over_mcp(opening))
    assert case.ticket.backend == "builtin" and "Jira's limit of 5" in case.ticket.note
    assert items.ticket(case.ticket.id).ticket.note == case.ticket.note


def test_without_jira_the_built_in_store_needs_no_reason(items: TicketItems) -> None:
    assert TicketOpening(items).open(request()).note == ""


def test_the_reason_is_not_lost_when_the_call_died_before_the_ticket_was_kept(
        items: TicketItems, jira: FakeJira, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    opening = TicketOpening(items, jira_store(jira))
    for number in range(5):
        opening.open(request(number))
    with monkeypatch.context() as patch:
        patch.setattr(items, "finish", lambda *_: (_ for _ in ()).throw(MemoryError()))
        with pytest.raises(MemoryError):
            opening.open(request(6))
    clock.now += BUSY_SECONDS + 1
    assert "Jira's limit of 5" in opening.open(request(6)).note


def test_a_call_that_died_after_jira_took_the_order_is_finished_later(items: TicketItems, jira: FakeJira,
                                                                      clock: Clock) -> None:
    waiting, tickets = approved(case_at("wait_for_person")), over_mcp(TicketOpening(items, jira_store(jira)))
    jira.faults = ["die after creating"]
    with pytest.raises(TicketsUnavailable, match="still waits"):
        act(waiting, tickets)
    with pytest.raises(TicketsUnavailable, match="being opened"):
        act(waiting, tickets)                      # nobody knows yet: the key stays held
    clock.now += BUSY_SECONDS + 1
    assert act(waiting, tickets).ticket.id == "SCT-1"
    assert list(jira.issues) == ["SCT-1"] and items.today().tickets == 1


def test_a_crash_before_the_ticket_was_kept_is_finished_later(
        items: TicketItems, jira: FakeJira, clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    opening = TicketOpening(items, jira_store(jira))
    with monkeypatch.context() as patch:
        patch.setattr(items, "finish", lambda *_: (_ for _ in ()).throw(MemoryError()))
        with pytest.raises(MemoryError):
            opening.open(request())
    clock.now += BUSY_SECONDS + 1
    assert opening.open(request()).ticket_id == "SCT-1"
    assert list(jira.issues) == ["SCT-1"]


def test_a_key_that_another_call_took_at_the_same_moment_is_refused(items: TicketItems) -> None:
    def another_call_is_faster() -> StoreChoice:
        items.take("C-1", lambda: StoreChoice("builtin"))
        return StoreChoice("jira")
    with pytest.raises(NothingOpened):
        items.take("C-1", another_call_is_faster)
    assert items.claim_of("C-1").backend == "builtin"


@pytest.mark.parametrize(("faults", "said"), [
    ([401], "sign-in"), ([400], r"HTTP 400, fields: summary"), ([429, 429, 429], "HTTP 429")])
def test_a_refusal_leaves_the_case_waiting_and_the_next_try_opens_it(
        items: TicketItems, jira: FakeJira, faults: list[int], said: str) -> None:
    waiting, tickets = approved(case_at("wait_for_person")), over_mcp(TicketOpening(items, jira_store(jira)))
    jira.faults = [*faults]
    with pytest.raises(TicketsUnavailable, match=said) as refusal:
        act(waiting, tickets)
    assert "secret words" not in str(refusal.value)
    assert act(waiting, tickets).ticket.id == "SCT-1"         # at once: it was certain that nothing happened


def test_too_many_requests_is_tried_again(items: TicketItems, jira: FakeJira) -> None:
    jira.faults = [429]
    assert TicketOpening(items, jira_store(jira)).open(request()).ticket_id == "SCT-1"


def test_a_server_error_after_an_order_is_not_sent_again(items: TicketItems, jira: FakeJira) -> None:
    jira.faults = [502]
    with pytest.raises(TicketsUnavailable, match="does not answer"):
        TicketOpening(items, jira_store(jira)).open(request())
    assert [call for call in jira.calls if call.startswith("POST")] == ["POST /rest/api/3/issue"]


def test_a_jira_that_is_away_opens_nothing(items: TicketItems) -> None:
    with running_jira() as gone:
        store = jira_store(gone)
    with pytest.raises(NothingOpened, match="not working"):
        TicketOpening(items, store).open(request())


def test_a_ticket_begun_in_jira_does_not_move_when_jira_is_switched_off(items: TicketItems,
                                                                        jira: FakeJira) -> None:
    jira.faults = [400]
    with pytest.raises(NothingOpened):
        TicketOpening(items, jira_store(jira)).open(request())
    with pytest.raises(TicketsUnavailable, match="switched off"):
        TicketOpening(items).open(request())


# --- how a ticket is doing --------------------------------------------------------------------------

@pytest.mark.parametrize(("labels", "outcome"), [
    (["cause-confirmed"], "cause_confirmed"), (["not-the-cause"], "not_the_cause"),
    (["no-action-needed"], "no_action_needed"), ([], None), (["cause-confirmed", "not-the-cause"], None)])
def test_a_closed_issue_says_how_it_ended_by_its_label(items: TicketItems, jira: FakeJira, labels: list[str],
                                                       outcome: str | None) -> None:
    tickets = over_mcp(TicketOpening(items, jira_store(jira)))
    ticket = tickets.open(request())
    assert tickets.status(ticket.ticket_id) == TicketState(status="open")
    jira.close("SCT-1", *labels)
    assert tickets.status(ticket.ticket_id) == TicketState(status="closed", outcome=outcome)


def test_an_unknown_ticket_is_a_lookup_error(items: TicketItems) -> None:
    with pytest.raises(LookupError):
        over_mcp(TicketOpening(items)).status("T-404")


# --- the server and its function --------------------------------------------------------------------

def test_the_server_lists_the_two_tools_of_the_contract() -> None:
    listed = {tool.name: (tool.input_schema, tool.output_schema, tool.annotations.read_only_hint)
              for tool in tool_definitions()}
    assert listed == {name: (tool.input.model_json_schema(), tool.output.model_json_schema(), not tool.writes)
                      for name, tool in TOOLS.items()}


def test_wrong_arguments_are_refused_in_one_line(items: TicketItems) -> None:
    result = run_tool(TicketOpening(items), IN_PROCESS, "open_ticket", {"case_id": "C-1"})
    assert result.is_error and result.content[0].text.startswith("invalid arguments for open_ticket")


# --- who may open a ticket ---------------------------------------------------------------------------

STEP, CHAT = "aref-dev-tower", "aref-dev-chat"


def session_of(role: str) -> str:
    """The ARN that AWS puts into the event for a caller that signs with ``role``."""
    return f"arn:aws:sts::111122223333:assumed-role/{role}/some-function"


@pytest.fixture
def function(monkeypatch: pytest.MonkeyPatch) -> Iterator[FunctionUrl]:
    """The tickets function with one role on its list."""
    monkeypatch.setenv("TICKETS_WRITERS", f" {STEP} ,")
    tickets_lambda._state.cache_clear()
    yield FunctionUrl(monkeypatch)
    tickets_lambda._state.cache_clear()


def test_the_function_behind_its_signed_address_does_the_same(function: FunctionUrl) -> None:
    function.signed_by(session_of(STEP))
    tickets = tickets_from_env(MemoryStore())
    opened = tickets.open(request())
    assert opened.backend == "builtin" and tickets.status(opened.ticket_id).status == "open"
    assert all(event["headers"]["authorization"].startswith("AWS4-HMAC-SHA256") for event in function.seen)


def test_a_role_that_is_not_on_the_list_may_look_and_not_open(function: FunctionUrl,
                                                              caplog: pytest.LogCaptureFixture) -> None:
    function.signed_by(session_of(STEP))
    tickets = tickets_from_env(MemoryStore())
    opened = tickets.open(request(1))
    function.signed_by(session_of(CHAT))
    with pytest.raises(TicketsUnavailable, match="Only the step after an approver's yes"):
        tickets.open(request(2))
    assert tickets.status(opened.ticket_id).status == "open"
    with pytest.raises(LookupError):
        tickets.status("T-0000000002")                                   # nothing was opened
    assert f"open_ticket refused for {CHAT}" in caplog.text
    assert TITLE not in caplog.text and BODY not in caplog.text


@pytest.mark.parametrize("arn", [
    None, "", 7, "aref-dev-tower", f"arn:aws:iam::111122223333:role/{STEP}",
    f"arn:aws:iam::111122223333:user/{STEP}", f"arn:aws:sts::111122223333:assumed-role/{STEP}",
    f"arn:aws:sts::111122223333:assumed-role/other/{STEP}", session_of(f"{STEP}-2"), f"{session_of(STEP)}\n",
    f"arn:aws:sts::111122223333:federated-user/{STEP}/x"])
def test_a_caller_without_a_proper_listed_role_opens_nothing(function: FunctionUrl, arn: object) -> None:
    function.signed_by(arn)
    with pytest.raises(TicketsUnavailable, match="Only the step"):
        tickets_from_env(MemoryStore()).open(request())


@pytest.mark.parametrize("context", [None, "x", {}, {"authorizer": None}, {"authorizer": {"iam": None}},
                                     {"authorizer": {"iam": {}}}, {"authorizer": {"lambda": {}}}])
def test_an_event_without_a_caller_may_not_write(monkeypatch: pytest.MonkeyPatch, context: object) -> None:
    monkeypatch.setenv("TICKETS_WRITERS", f"{STEP},unknown")
    assert tickets_lambda.asker_of({"requestContext": context}) == Asker("unknown", may_write=False)


@pytest.mark.parametrize("writers", [None, "", " , "])
def test_an_empty_list_means_that_nobody_may_open(function: FunctionUrl, monkeypatch: pytest.MonkeyPatch,
                                                  writers: str | None) -> None:
    if writers is None:
        monkeypatch.delenv("TICKETS_WRITERS")
    else:
        monkeypatch.setenv("TICKETS_WRITERS", writers)
    function.signed_by(session_of(STEP))
    with pytest.raises(TicketsUnavailable, match="Only the step"):
        tickets_from_env(MemoryStore()).open(request())


def test_a_tickets_function_that_is_away_is_one_plain_line(monkeypatch: pytest.MonkeyPatch) -> None:
    from botocore.credentials import Credentials
    signature = tickets_client.SigV4(credentials=Credentials("AKIDEXAMPLE", "secret"))
    monkeypatch.setattr(tickets_client, "SigV4", lambda: signature)
    monkeypatch.setenv("TICKETS_MCP_URL", "http://127.0.0.1:9/mcp")
    with pytest.raises(TicketsUnavailable, match="does not answer"):
        tickets_from_env(MemoryStore()).status("T-1")


# --- the secret -------------------------------------------------------------------------------------

def test_the_token_and_the_email_are_never_in_the_logs_or_the_trace(
        items: TicketItems, jira: FakeJira, caplog: pytest.LogCaptureFixture,
        capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    memory = pytest.importorskip("opentelemetry.sdk.trace.export.in_memory_span_exporter")
    exporter = memory.InMemorySpanExporter()
    monkeypatch.setenv("AR_TRACE_CONTENT", "1")
    tracing.set_exporter(exporter)
    caplog.set_level(logging.DEBUG)
    tickets = over_mcp(TicketOpening(items, jira_store(jira)))
    jira.faults = [401]
    with pytest.raises(TicketsUnavailable) as refusal:
        tickets.open(request())
    assert tickets.open(request()).backend == "jira"
    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == ["execute_tool open_ticket"] * 2
    signature = base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
    assert jira.signed_in == {f"Basic {signature}"}                  # it was really used
    left = "".join([caplog.text, *capfd.readouterr(), str(refusal.value), repr(client_of(jira).account),
                    *(span.to_json() for span in spans)])
    assert "open_ticket" in left
    for value in (EMAIL, TOKEN, signature):
        assert value not in left


def test_the_account_comes_from_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not jira_client.is_on()
    monkeypatch.setenv("JIRA_SECRET", json.dumps(GOOD_SECRET))
    account = jira_client.account_from_env()
    assert jira_client.is_on() and (account.site, account.project) == (GOOD_SECRET["site"], "SCT")


@pytest.mark.parametrize("secret", [
    "not json", "[]", json.dumps({**GOOD_SECRET, "site": "https://evil.example"}),
    json.dumps({**GOOD_SECRET, "project": 'SCT" OR 1'}), json.dumps({"site": GOOD_SECRET["site"]})])
def test_an_unusable_secret_is_refused_without_quoting_it(monkeypatch: pytest.MonkeyPatch,
                                                          secret: str) -> None:
    monkeypatch.setenv("JIRA_SECRET", secret)
    with pytest.raises(ValueError, match="runbook") as refusal:
        jira_client.account_from_env()
    assert str(refusal.value) == jira_client.BAD_SECRET
    assert refusal.value.__context__ is None


# --- the check command ------------------------------------------------------------------------------

def test_the_check_finds_the_project(jira: FakeJira) -> None:
    assert jira_check.check(client_of(jira)) == "Jira reachable, project SCT found"


def test_the_check_says_that_jira_is_off(capsys: pytest.CaptureFixture[str]) -> None:
    assert jira_check.main() == 1
    assert capsys.readouterr().out == "Jira is off: no secret name is configured.\n"


def test_the_check_names_a_bad_secret_and_nothing_in_it(monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("JIRA_SECRET", f"broken {TOKEN}")
    assert jira_check.main() == 1
    assert capsys.readouterr().out == f"{jira_client.BAD_SECRET}\n"
