"""Terraform and the code agree on the tickets function (tickets.tf). The resources themselves are checked by
``infra/modules/app/tests/tickets.tftest.hcl``."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from agentic_reporting.agents.action import jira_client, tickets_client, tickets_lambda  # noqa: E402
from agentic_reporting.agents.action.ticket_items import BUSY_SECONDS  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
TF = (ROOT / "infra" / "modules" / "app" / "tickets.tf").read_text(encoding="utf-8")


def test_a_key_is_held_for_longer_than_the_function_can_live() -> None:
    lives = int(re.search(r"tickets_timeout += (\d+)", TF).group(1))
    assert lives < tickets_client.OPEN_SECONDS < BUSY_SECONDS


def test_the_function_gets_the_settings_that_the_code_reads() -> None:
    for name in (f"{jira_client.SECRET}_ID", "STATE_TABLE", "PRODUCT_URL", "TICKETS_MCP_URL",
                 tickets_lambda.WRITERS):
        assert re.search(rf"\b{name} +=", TF), name


def test_the_function_can_be_called_through_its_address_only() -> None:
    """A direct call brings an event that the caller wrote, with any role in it. So whoever gets the right
    to call gets it for the address only: there AWS writes the role into the event."""
    rights = TF[TF.index('data "aws_iam_policy_document" "call_tickets"'):]
    assert re.search(r'"lambda:InvokeFunction"\]\s+resources[^\n]+\s+condition {\s+test += "Bool"\s+'
                     r'variable += "lambda:InvokedViaFunctionUrl"\s+values += \["true"\]', rights)


def test_the_boundary_allows_every_right_that_tickets_tf_asks_for() -> None:
    """So switching it on needs no new permission."""
    boundary = json.loads((ROOT / "infra" / "bootstrap" / "boundary.json.tftpl").read_text(encoding="utf-8"))
    allowed = {action for statement in boundary["Statement"] for action in (
        [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])}
    wanted = set(re.findall(r'"((?:lambda|logs|secretsmanager|dynamodb):[A-Z]\w+)"', TF)) - {
        "lambda:FunctionUrlAuthType", "lambda:InvokedViaFunctionUrl", "dynamodb:LeadingKeys"}   # conditions
    assert "secretsmanager:GetSecretValue" in wanted and "dynamodb:*" in allowed
    assert {action for action in wanted - allowed if not action.startswith("dynamodb:")} == set()
