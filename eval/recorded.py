"""Recorded replies for the evals: a real model call that was paid once is read back the next time.

    REPLY_STORE=file:///C:/replies python -m eval.chat_eval --provider bedrock-converse

Without ``REPLY_STORE`` nothing is recorded and every eval runs as before. ``--fake`` runs are never
recorded. Read ``agentic_reporting/core/recorded_replies.py`` for what counts as the same call.
``--repeats`` then measures nothing new: each repeat reads the first reply back.

Three things are still paid each time: embeddings, pictures sent to a vision model, and the
single-agent arm of ``investigate_eval``. They do not go through a provider's ``complete``.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from agentic_reporting.core.recorded_replies import RecordedReplies, open_recordings
from agentic_reporting.core.recordings import STORE_VARIABLE

# The run in progress; one process runs one eval at a time.
_session: RecordedReplies | None = None
_meter: Callable[[Any], Any] | None = None


def run(main: Callable[[], int]) -> int:
    """Run one eval; with ``REPLY_STORE`` set, share one session and end with its report line."""
    global _session
    if not os.environ.get(STORE_VARIABLE):
        return main()
    _session = session = RecordedReplies(open_recordings())
    try:
        return main()
    finally:
        _session = None
        report = session.report()
        if report.hits or report.misses:
            print(report)


@contextmanager
def metered(meter: Callable[[Any], Any]) -> Iterator[None]:
    """Put ``meter`` around every model of the run, below the recordings: it sees only the calls that are
    really made and paid, not those that are read back."""
    global _meter
    _meter = meter
    try:
        yield
    finally:
        _meter = None


def wrap(provider: Any) -> Any:
    """``provider`` with its replies recorded and metered, as far as this run asked for it."""
    paid = _meter(provider) if _meter else provider
    return _session.wrap(paid) if _session else paid
