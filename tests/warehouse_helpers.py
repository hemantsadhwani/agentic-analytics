"""An empty warehouse for a test: a database of its own on the Postgres that ``TEST_POSTGRES_URL`` names.

Its text sorts by bytes, as in SQLite and Aurora DSQL.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest

from agentic_reporting.data import warehouse


@contextmanager
def empty_warehouse() -> Iterator[str]:
    """The address of a new database, set as the app's warehouse; both are gone afterwards."""
    server = os.environ.get("TEST_POSTGRES_URL")
    if not server:
        pytest.skip("TEST_POSTGRES_URL is not set")
    psycopg = pytest.importorskip("psycopg")
    pytest.importorskip("sqlglot")
    name = f"wh_{uuid4().hex[:8]}"
    url = server.rsplit("/", 1)[0] + f"/{name}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name} TEMPLATE template0 ENCODING 'UTF8' "
                      "LC_COLLATE 'C' LC_CTYPE 'C'")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SALES_WAREHOUSE_URL", url)
        yield url
    warehouse._POOLS.clear()
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
