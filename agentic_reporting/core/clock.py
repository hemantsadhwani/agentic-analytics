"""The time now as text, and months counted forward and back."""

from __future__ import annotations

import time
from datetime import UTC, datetime


def iso_now() -> str:
    """The time now in UTC, to the second: ``2026-12-29T06:30:00+00:00``."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def iso_now_z() -> str:
    """The time now in UTC, to the second, with a Z: ``2026-12-29T06:30:00Z`` (the ingest records)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def iso_at(seconds: float) -> str:
    """A moment given in seconds since 1970, in the same form as ``iso_now``."""
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")


def add_months(month: str, count: int) -> str:
    """The month ``count`` months later, earlier when negative: ``2013-12`` and 1 → ``2014-01``."""
    year, month_index = divmod(int(month[:4]) * 12 + int(month[5:7]) - 1 + count, 12)
    return f"{year:04d}-{month_index + 1:02d}"
