"""The client secret's two homes (``secret_store.py``): the environment, or Secrets Manager (moto)."""

from __future__ import annotations

import json

import pytest

from agentic_reporting.core import demand_review, secret_store

NAME = "DEMAND_CLIENT_SECRET"


@pytest.fixture
def aws(monkeypatch):
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv(NAME, raising=False)
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(key, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        yield


def test_the_value_itself_needs_no_aws(monkeypatch):
    monkeypatch.setenv(NAME, " s3cret ")
    assert secret_store.is_set(NAME) and secret_store.read(NAME) == "s3cret"


def test_the_name_is_looked_up_in_secrets_manager(aws, monkeypatch):
    import boto3
    arn = boto3.client("secretsmanager").create_secret(Name="aref-test", SecretString="from-aws")["ARN"]
    assert not secret_store.is_set(NAME)
    monkeypatch.setenv(f"{NAME}_ID", arn)
    assert secret_store.is_set(NAME) and secret_store.read(NAME) == "from-aws"


def test_an_unreadable_secret_hides_reviews_and_breaks_nothing(aws, monkeypatch, capsys):
    for key in ("DEMAND_AGENT_URL", "DEMAND_TOKEN_URL", "DEMAND_CLIENT_ID", "DEMAND_RESOURCE"):
        monkeypatch.setenv(key, "https://x.test")
    monkeypatch.setenv("DEMAND_ENABLED", "1")
    monkeypatch.setenv(f"{NAME}_ID", "aref-missing")
    monkeypatch.setattr(demand_review, "_REVIEWS", None)
    assert demand_review.enabled() and demand_review.from_env() is None
    line = json.loads(capsys.readouterr().out)
    assert line == {"event": "secret_unreadable", "error": "ResourceNotFoundException"}
