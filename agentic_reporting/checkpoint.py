"""Where a report run's checkpoints live: a SQLite file locally, a DynamoDB table in the cloud.

The graph pauses at the human gate. The pause must survive until a person answers: maybe
in another shell, another container, or another Lambda call tomorrow. So every step is saved
by a LangGraph *checkpointer*.

    checkpointer_for()                          # $REPORT_CHECKPOINT_DB, else the local file
    checkpointer_for("sqlite:///path/cp.sqlite")  # or a plain path
    checkpointer_for("dynamodb://report-checkpoints")

DynamoDB uses ``DynamoDBSaver`` from ``langgraph-checkpoint-aws`` (the LangChain AWS team's
package; ADR-0024 says which version was tested and how). We do not write our own saver.
It is imported only when a ``dynamodb://`` URL is opened, so the local path needs no boto3.

The audit log and the shared state are no longer in the checkpoint file: they are on the
state store (``audit.py``, ADR-0024).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_CHECKPOINT_DB = Path(".agentic_reporting") / "checkpoints.sqlite"
DYNAMODB = "dynamodb://"
SQLITE = "sqlite:///"
KEEP_DAYS = 90            # a paused run waits this long for its approver; then DynamoDB deletes it


def sqlite_path(url: str | os.PathLike[str]) -> Path | None:
    """The file of a SQLite checkpoint location (a path or ``sqlite:///``); None for DynamoDB."""
    s = str(url)
    if s.startswith(DYNAMODB):
        return None
    return Path(s[len(SQLITE):] if s.startswith(SQLITE) else s)


def default_checkpointer(path: str | os.PathLike[str] | None = None):
    """SQLite checkpointer at ``path`` / $REPORT_CHECKPOINT_DB / .agentic_reporting/checkpoints.sqlite."""
    from langgraph.checkpoint.sqlite import SqliteSaver

    db = Path(path or os.environ.get("REPORT_CHECKPOINT_DB") or DEFAULT_CHECKPOINT_DB)
    db.parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(sqlite3.connect(str(db), check_same_thread=False))
    saver.setup()
    return saver


def checkpointer_for(url: str | os.PathLike[str] | None = None, *, s3_bucket: str | None = None):
    """Open the checkpointer named by ``url``, else ``$REPORT_CHECKPOINT_DB``, else the local file.

    ``dynamodb://<table>``: the table must already exist (``table_definition``). Reads are
    strongly consistent, because the call that resumes a run may come right after the call
    that paused it. ``s3_bucket``: where the saver puts a checkpoint above 350 KB (DynamoDB
    items stop at 400 KB); without it such a checkpoint fails. The region and credentials come
    from the usual AWS settings (the Lambda's role in the cloud; ``moto`` in the tests).
    """
    url = str(url or os.environ.get("REPORT_CHECKPOINT_DB") or DEFAULT_CHECKPOINT_DB)
    if "://" in url and not url.startswith((DYNAMODB, SQLITE)):
        raise ValueError(f"unknown checkpoint URL {url.split('://')[0]}://: use dynamodb://<table>, "
                         "sqlite:///<file> or a file path")
    if not url.startswith(DYNAMODB):
        return default_checkpointer(sqlite_path(url))
    table = url[len(DYNAMODB):]
    if not table or "/" in table:
        raise ValueError(f"bad checkpoint URL {url!r}: use dynamodb://<table>")
    from langgraph_checkpoint_aws import DynamoDBSaver
    return DynamoDBSaver(table, consistent_read=True, ttl_seconds=KEEP_DAYS * 86400,
                         s3_offload_config={"bucket_name": s3_bucket} if s3_bucket else None)


def table_definition(table: str) -> dict[str, Any]:
    """``create_table`` arguments for the checkpoint table: the shape ``DynamoDBSaver`` reads.

    Two string keys, ``PK`` (partition) and ``SK`` (sort). Pay per request. The saver writes
    each item's end (now + ``KEEP_DAYS``) in ``ttl``; the deployed table deletes by it (``web.tf``).
    """
    return {
        "TableName": table,
        "KeySchema": [{"AttributeName": "PK", "KeyType": "HASH"},
                      {"AttributeName": "SK", "KeyType": "RANGE"}],
        "AttributeDefinitions": [{"AttributeName": "PK", "AttributeType": "S"},
                                 {"AttributeName": "SK", "AttributeType": "S"}],
        "BillingMode": "PAY_PER_REQUEST",
    }
