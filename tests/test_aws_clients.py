"""Every model call has a limit of its own, set per function (design audit, 23 Dec 2026)."""

from __future__ import annotations

import socket
import time

import pytest

pytest.importorskip("boto3")

from agentic_reporting.core.aws_clients import bedrock_runtime
from agentic_reporting.core.guardrail import READ_SECONDS, BedrockGuardrail
from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
from agentic_reporting.data.embeddings import BedrockEmbedder


@pytest.fixture(autouse=True)
def fake_aws(monkeypatch):
    for name in ("AWS_PROFILE", "MODEL_READ_TIMEOUT_S", "MODEL_ATTEMPTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")


def limits(client) -> tuple[float, float, int]:
    config = client.meta.config
    return config.connect_timeout, config.read_timeout, config.retries["total_max_attempts"]


def test_the_function_sets_the_limits_for_chat_model_and_embedder(monkeypatch):
    assert limits(bedrock_runtime()) == (3, 60, 3)
    monkeypatch.setenv("MODEL_READ_TIMEOUT_S", "12")
    monkeypatch.setenv("MODEL_ATTEMPTS", "2")
    assert limits(BedrockConverseProvider("google.gemma-3-12b-it").client) == (3, 12, 2)
    assert limits(BedrockEmbedder("amazon.titan-embed-text-v2:0").client) == (3, 12, 2)


def test_the_guardrail_has_its_own_short_limit(monkeypatch):
    monkeypatch.setenv("MODEL_READ_TIMEOUT_S", "45")
    assert limits(BedrockGuardrail("g-1").client) == (3, READ_SECONDS, 2)


def test_a_service_that_never_answers_lets_the_answer_through(monkeypatch):
    """A real socket that accepts the call and stays silent: the guardrail gives up and says so."""
    monkeypatch.setattr("agentic_reporting.core.guardrail.READ_SECONDS", 0.3)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", f"http://127.0.0.1:{silent.getsockname()[1]}")
        started = time.perf_counter()
        verdict = BedrockGuardrail("g-1").check_input("How many bikes were sold?")
        waited = time.perf_counter() - started
    assert not verdict.blocked and verdict.error == "ReadTimeoutError"
    assert waited < 10
