"""The one daily dollar cap (``day_budget.py``) on DynamoDB, with moto: no network, no real call."""

from __future__ import annotations

import time

import pytest

from agentic_reporting.core.day_budget import DynamoBudget, MemoryBudget


@pytest.fixture(params=["memory", "dynamodb"])
def budget(request, monkeypatch):
    if request.param == "memory":
        yield MemoryBudget(3, 0.5)
        return
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(key, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        import boto3
        boto3.client("dynamodb").create_table(
            TableName="budget", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "day", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "day", "AttributeType": "S"}])
        yield DynamoBudget("budget", 3, 0.5)


def test_questions_and_dollars_each_stop_the_public_chat(budget):
    assert [budget.admit() for _ in range(4)] == [True, True, True, False]
    assert budget.under_cap()                      # the questions ran out, not the dollars


def test_dollars_spent_elsewhere_stop_the_first_public_question_too(budget):
    budget.spend(0.3)                              # signed in, before any public question today
    budget.spend(0.2)
    assert not budget.under_cap() and not budget.admit()
    assert budget.status()["calls"] == 0


def test_a_day_opened_by_a_signed_in_question_also_expires(budget):
    budget.spend(0.1)
    if isinstance(budget, DynamoBudget):
        item = budget.client.scan(TableName="budget")["Items"][0]
        assert float(item["expires"]["N"]) > time.time() + 29 * 86400
