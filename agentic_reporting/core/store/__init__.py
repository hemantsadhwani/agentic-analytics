"""Stored state: one small interface, four back ends (ADR-0020). Every item has an owner (ADR-0019).

    from agentic_reporting.core.store import open_store
    store = open_store()                       # $STATE_STORE, else a local SQLite file
    store.put("u:asha", "saved_question", "q1", {"text": "sales by region"})

URL forms:

    memory://                        MemoryStore   (tests, one process)
    sqlite:///path/to/state.sqlite   SqliteStore   (the local default)
    dynamodb://<table>               DynamoStore   (the cloud; needs boto3)
    postgresql://user@host/db        PostgresStore (needs psycopg; run .setup() once)

boto3 and psycopg are imported only when their back end is opened, so the default path
needs neither.
"""

from __future__ import annotations

import os

from agentic_reporting.core.store.base import (
    ORG,
    AddOptions,
    PutOptions,
    StateStore,
    check_names,
    valid_owner,
)

DEFAULT_URL = "sqlite:///.agentic_reporting/state.sqlite"

__all__ = ["DEFAULT_URL", "ORG", "AddOptions", "PutOptions", "StateStore", "check_names", "open_store",
           "service_store", "valid_owner"]


def service_store() -> StateStore:
    """The state store of a running service: the state table in the cloud (``STATE_TABLE``), else
    ``STATE_STORE`` if set, else memory (a local run: its records last as long as the process)."""
    if table := os.environ.get("STATE_TABLE"):
        return open_store(f"dynamodb://{table}")
    return open_store(os.environ.get("STATE_STORE") or "memory://")


def open_store(url: str | None = None) -> StateStore:
    """Open the store named by ``url``, else ``$STATE_STORE``, else ``DEFAULT_URL``."""
    url = url or os.environ.get("STATE_STORE") or DEFAULT_URL
    if url == "memory://":
        from agentic_reporting.core.store.memory import MemoryStore
        return MemoryStore()
    if url.startswith("sqlite:///") and len(url) > len("sqlite:///"):
        from agentic_reporting.core.store.sqlite import SqliteStore
        return SqliteStore(url[len("sqlite:///"):])
    if url.startswith("dynamodb://") and len(url) > len("dynamodb://"):
        from agentic_reporting.core.store.dynamodb import DynamoStore
        return DynamoStore(url[len("dynamodb://"):])
    if url.startswith(("postgresql://", "postgres://")):
        from agentic_reporting.core.store.postgres import PostgresStore
        return PostgresStore(url)
    raise ValueError(f"unknown state store URL {url!r}: use memory://, sqlite:///<path>, "
                     "dynamodb://<table> or postgresql://...")
