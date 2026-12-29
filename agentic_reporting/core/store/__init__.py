"""Stored state: one small interface, four back ends (ADR-0020). Every item has an owner (ADR-0019).

    from agentic_reporting.core.store import open_from_env, open_store
    store = open_store()                       # a new one: $STATE_STORE, else a local SQLite file
    store = open_from_env()                    # the product's shared one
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
from functools import lru_cache

from agentic_reporting.core.store.base import (
    ORG,
    AddOptions,
    PutOptions,
    StateStore,
    check_names,
    valid_owner,
)

DEFAULT_URL = "sqlite:///.agentic_reporting/state.sqlite"

__all__ = ["DEFAULT_URL", "ORG", "AddOptions", "PutOptions", "StateStore", "check_names", "open_from_env",
           "open_store", "store_from_env", "valid_owner"]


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


def store_from_env() -> StateStore | None:
    """The product's one store, or None where the environment names none: for work that may be left out then,
    such as feedback and the Operations rows. The state table (``STATE_TABLE``) comes before ``STATE_STORE``.
    One store per process, so what one part writes another part reads."""
    table = os.environ.get("STATE_TABLE")
    url = f"dynamodb://{table}" if table else os.environ.get("STATE_STORE")
    return _shared(url) if url else None


def open_from_env() -> StateStore:
    """The product's one store, for work that cannot be done without one, such as cases and tickets. Where the
    environment names none it is memory, which lasts as long as the process (a local run)."""
    return store_from_env() or _shared("memory://")


@lru_cache(maxsize=4)
def _shared(url: str) -> StateStore:
    return open_store(url)
