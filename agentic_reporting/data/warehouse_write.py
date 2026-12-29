"""Writing to the warehouse: rows in small batches, and who may read them (ADR-0050).

Shared by the two writers, the sales pipeline and the forecast pipeline. Each writes a new schema,
checks it, and only then tells the readers its name. Aurora DSQL changes at most 3,000 rows in one
transaction, so rows are copied in batches, several at once.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any

from agentic_reporting.data.warehouse import again_after_a_change, connect

ROWS_IN_ONE_TRANSACTION = 2_000             # Aurora DSQL's limit is 3,000
CONNECTIONS = 8


@dataclass(frozen=True)
class Readers:
    """``role`` is the database role that may only read; ``arns`` are the AWS roles that may use it
    (none in tests: there is no AWS)."""
    role: str = ""
    arns: tuple[str, ...] = ()


def table_exists(owner: Any, schema: str, table: str) -> bool:
    found = owner.execute("SELECT 1 FROM information_schema.tables "
                          "WHERE table_schema = %s AND table_name = %s", (schema, table)).fetchone()
    return found is not None


def copy_rows(url: str, table: str, columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    """Every row into ``table``. A batch is one transaction: it is there whole or not at all. The batches
    are dealt out to a few workers, and each keeps one connection: opening one can take seconds."""
    batches = list(_batches(rows))
    shares = [share for start in range(CONNECTIONS) if (share := batches[start::CONNECTIONS])]
    with ThreadPoolExecutor(CONNECTIONS) as workers:
        waiting = [workers.submit(_copy_batches, url, table, columns, share) for share in shares]
        for share in waiting:
            share.result()


def _batches(rows: Sequence[Sequence[Any]]) -> Iterator[Sequence[Sequence[Any]]]:
    for start in range(0, len(rows), ROWS_IN_ONE_TRANSACTION):
        yield rows[start:start + ROWS_IN_ONE_TRANSACTION]


def _copy_batches(url: str, table: str, columns: Sequence[str],
                  batches: Sequence[Sequence[Sequence[Any]]]) -> None:
    connection = connect(url, read_only=False)
    try:
        for batch in batches:
            again_after_a_change(partial(_copy_batch, connection, table, columns, batch))
    finally:
        connection.close()


def _copy_batch(connection: Any, table: str, columns: Sequence[str], batch: Sequence[Sequence[Any]]) -> None:
    with connection.cursor().copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in batch:
            copy.write_row(row)


def let_sign_in(owner: Any, readers: Readers) -> None:
    """The reader role exists, and Aurora DSQL lets these AWS roles use it. Safe to repeat."""
    if owner.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (readers.role,)).fetchone() is None:
        owner.execute(f"CREATE ROLE {readers.role} WITH LOGIN")
    for arn in readers.arns:
        owner.execute(f"AWS IAM GRANT {readers.role} TO '{arn}'")


def let_read(owner: Any, schema: str, readers: Readers) -> None:
    """The reader role sees this schema and can change nothing."""
    if not readers.role:
        return
    let_sign_in(owner, readers)
    owner.execute(f"GRANT USAGE ON SCHEMA {schema} TO {readers.role}")
    owner.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {readers.role}")


def drop_old(owner: Any, prefix: str, live_schema: str, keep: int) -> None:
    """Keep the live schema and the newest others, ``keep`` in all; drop the rest."""
    rows = owner.execute("SELECT nspname FROM pg_namespace ORDER BY oid DESC").fetchall()
    others = [name for (name,) in rows if name.startswith(prefix) and name != live_schema]
    for name in others[keep - 1:]:
        owner.execute(f"DROP SCHEMA {name} CASCADE")
