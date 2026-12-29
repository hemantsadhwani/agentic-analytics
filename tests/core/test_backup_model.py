"""The backup model (``core/providers/backup.py``), offline: stub Bedrock clients, real provider code."""

from __future__ import annotations

import json

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from test_converse_provider import GOOD, MSG, Stub, reply

from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.core.providers.backup import BackupProvider
from agentic_reporting.core.providers.base import pick_tool
from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
from agentic_reporting.core.providers.router import get_provider

MAIN, BACKUP = "google.gemma-3-12b-it", "deepseek.v3.2"
TOOL = [{"name": "forecast", "description": "d", "input_schema": {"type": "object", "properties": {}}}]


def refused(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "m"}}, "Converse")


def pair(main_replies: list, backup_replies: list) -> tuple[BackupProvider, Stub, Stub]:
    main, backup = Stub(main_replies), Stub(backup_replies)
    return BackupProvider(BedrockConverseProvider(MAIN, client=main),
                          BedrockConverseProvider(BACKUP, client=backup)), main, backup


def draft(provider: BackupProvider):
    return provider.complete(system="s", messages=MSG, max_tokens=300, schema=SectionDraft)


@pytest.mark.parametrize("failure", [
    refused("ThrottlingException"), refused("ServiceUnavailableException"),
    refused("ResourceNotFoundException"), refused("AccessDeniedException"),
    ReadTimeoutError(endpoint_url="x"), ConnectTimeoutError(endpoint_url="x")])
def test_the_backup_answers_when_the_main_model_cannot(failure, capsys, monkeypatch):
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Test")
    provider, main, backup = pair([failure], [reply(tool=GOOD, i=1000, o=100)])
    r = draft(provider)
    assert (r.model, len(main.calls), len(backup.calls)) == (BACKUP, 1, 1)
    assert r.cost_usd == pytest.approx((1000 * 0.74 + 100 * 2.22) / 1e6)      # the backup's price
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0]["event"] == "model_backup" and (lines[0]["from"], lines[0]["to"]) == (MAIN, BACKUP)
    assert lines[1]["ModelBackups"] == 1


def test_a_working_main_model_never_calls_the_backup(capsys):
    provider, _, backup = pair([reply(tool=GOOD)], [])
    assert draft(provider).model == MAIN and backup.calls == [] and capsys.readouterr().out == ""


def test_our_own_bad_request_is_not_hidden():
    provider, _, backup = pair([refused("ValidationException")] * 2, [reply(tool=GOOD)])
    with pytest.raises(ClientError):
        draft(provider)
    assert backup.calls == []


def test_when_both_fail_the_second_error_is_raised():
    provider, _, _ = pair([refused("ThrottlingException")], [refused("ServiceUnavailableException")])
    with pytest.raises(ClientError, match="ServiceUnavailableException"):
        draft(provider)


def test_a_tool_pick_goes_to_the_backup_too():
    used = {"output": {"message": {"content": [{"toolUse": {"name": "forecast", "input": {}}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1}}
    provider, _, _ = pair([refused("ThrottlingException")], [used])
    got = pick_tool(provider, system="s", messages=MSG, tools=TOOL, max_tokens=50)
    assert (got.tool, got.model) == ("forecast", BACKUP)


def test_the_router_adds_a_backup_only_where_it_makes_sense(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", MAIN)
    monkeypatch.delenv("BACKUP_MODEL", raising=False)
    assert not isinstance(get_provider("bedrock-converse"), BackupProvider)
    monkeypatch.setenv("BACKUP_MODEL", BACKUP)
    both = get_provider("bedrock-converse")
    assert isinstance(both, BackupProvider) and (both.model, both.backup.model) == (MAIN, BACKUP)
    assert (both.main.attempts, both.backup.attempts) == (1, 1)
    assert not isinstance(get_provider("bedrock-converse", BACKUP), BackupProvider)   # it is the backup
    assert not isinstance(get_provider("fake"), BackupProvider)
