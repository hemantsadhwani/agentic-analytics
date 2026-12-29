"""One day's feedback as one file: ``feedback/YYYY-MM-DD.jsonl`` in the artifacts bucket (ADR-0056).

    python -m agentic_reporting.core.feedback_export --day 2026-12-29    # by hand, for a missed night

A schedule calls ``handler`` a few minutes after midnight UTC, for the day that has just ended
(``infra/modules/app/feedback.tf``). The file is written whole from the state table, so a second run writes
the same file. A day without a signal gives an empty file: that says "nobody said anything", and a
missing file says "the export did not run". The improvement team reads these files.
"""

from __future__ import annotations

import argparse
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from agentic_reporting.core import feedback, jsonlines
from agentic_reporting.core.blobs import BlobStore, open_blobs
from agentic_reporting.core.store import StateStore, store_from_env

FOLDER = "feedback"


def export_day(store: StateStore, blobs: BlobStore, day: date) -> int:
    """Write the file of ``day``; returns how many signals it holds."""
    lines = [signal.to_json_line() + "\n" for signal in feedback.of_day(store, day)]
    blobs.put(f"{FOLDER}/{day}.jsonl", "".join(lines).encode("utf-8"), "application/x-ndjson")
    return len(lines)


def export_from_env(day: date) -> dict[str, Any]:
    """Export ``day`` from the state table to the artifacts bucket that the environment names."""
    store = store_from_env()
    if store is None:
        raise RuntimeError("STATE_TABLE is not set: there is no feedback to export")
    count = export_day(store, open_blobs(f"s3://{os.environ['ARTIFACTS_BUCKET']}"), day)
    done = {"event": "feedback_exported", "day": str(day), "signals": count}
    jsonlines.emit(done)
    return done


def handler(_event: dict[str, Any], _context: Any) -> dict[str, Any]:
    """The Lambda: yesterday (UTC)."""
    return export_from_env(datetime.now(UTC).date() - timedelta(days=1))


def main(argv: list[str] | None = None) -> None:
    """Export one day by hand."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--day", type=date.fromisoformat, required=True, help="YYYY-MM-DD, in UTC")
    export_from_env(parser.parse_args(argv).day)


if __name__ == "__main__":
    main()
