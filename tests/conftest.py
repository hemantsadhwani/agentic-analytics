"""Shared fixtures: SYNTHETIC sample databases built once per session, and a clean env.

No test reaches a real model: every provider here is ``FactsFakeProvider`` /
``FabricatingProvider`` / ``FakeProvider``, or a stub at the provider boundary.
"""

from __future__ import annotations

from pathlib import Path

import orjson_guard
import pytest

orjson_guard.install()     # before any test module imports the product: see orjson_guard.py

from samples import make_ops_db, make_sales_db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SALES_SPEC = ROOT / "specs" / "sales_mbr.yaml"
OPS_SPEC = ROOT / "specs" / "ops_weekly.yaml"


def pytest_sessionfinish(session, exitstatus):
    """A run that called orjson fails, even when every test passed (orjson_guard.py)."""
    if orjson_guard.CALLS:
        print("\norjson was called during this run. Its open advisories now apply:\n"
              + orjson_guard.report())
        session.exitstatus = 1


@pytest.fixture(scope="session")
def sales_db(tmp_path_factory) -> Path:
    return make_sales_db.build(tmp_path_factory.mktemp("data") / "sales.sqlite")


@pytest.fixture(scope="session")
def ops_db(tmp_path_factory) -> Path:
    return make_ops_db.build(tmp_path_factory.mktemp("data") / "ops.sqlite")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "LLM_PROVIDER", "LLM_MODEL", "REPORT_CHECKPOINT_DB",
                "REPORT_APPROVER", "LOGFIRE_TOKEN", "AR_TRACING", "AR_TRACE_EXPORT",
                "AR_TRACE_CONTENT", "AR_TRACE_SERVICE", "AR_ENV", "AR_METRICS_NAMESPACE", "AR_RELEASE",
                "REPORT_USER", "REPORT_ROLES", "REPORT_FOUR_EYES",
                "STATE_STORE", "BLOB_STORE"):
        monkeypatch.delenv(var, raising=False)
    from agentic_reporting.core import tracing
    tracing.reset()     # a developer's own trace settings must never make a test send spans
    yield
    tracing.reset()
