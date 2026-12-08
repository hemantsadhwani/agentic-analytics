"""Live progress from the chat core: named stages, reported as they really start and finish.

The AG-UI routes (``service.py``, ADR-0031) show "understood, SQL written, SQL run, checked"
while the answer is being made. Those events must be true: each one is sent from the place in
the core where that stage runs, never made up afterwards from the finished answer.

    with progress.reporting(callback):      # the service, on the chat core's thread
        app.ask(payload)                    # the core calls progress.stage(...) as it works

``callback(event, name)`` gets ``event`` = ``"started"`` or ``"finished"`` and the stage name.
With no callback set (every caller except the AG-UI routes) ``stage`` does nothing at all.
A callback that fails is ignored: progress must never break an answer. A stage that raises
still reports ``finished`` (the pair always closes); the outcome is in the answer, not here.

The callback lives in a context variable, not in every function signature, so no existing
caller, test or audit line changes. It is set and cleared on the thread that runs the core.

Stages (where each is reported):

* ``understand``: names, metric and tables from the question (``chat._ask``); for a forecast
  question, names and unit (``forecast_chat.forecast_answer``)
* ``rewrite``: a follow-up turned into a standalone question (``session.ask_as``, signed in)
* ``resolve_dates``: time words to exact dates, anchored on the data (``chat._answer_sql``)
* ``write_sql`` / ``run_sql``: the model writes the SQL; it runs read-only (``sql_writer``);
  a repair repeats the pair
* ``run_sql_earlier``: the same SQL with the second period's dates (``chat._compare``)
* ``retrieve``: hybrid search over the documents (``chat._documents_answer``)
* ``list_tools`` / ``pick_tool`` / ``check_pick`` / ``call_tool``: the forecast route
  (``forecast_chat``); a repair repeats ``pick_tool`` and ``check_pick``
* ``write_cypher`` / ``run_cypher``: the graph route (``text_to_cypher.ask``)
* ``write_answer``: the model writes the words, or code fills a template
* ``check``: the number checker reads the words (``check_section``; ``rag._check``)
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

Callback = Callable[[str, str], None]          # (event: "started" | "finished", stage name)

_CALLBACK: ContextVar[Callback | None] = ContextVar("agentic_reporting_progress", default=None)


@contextmanager
def reporting(callback: Callback | None) -> Iterator[None]:
    """Send this block's stages to ``callback``. Cleared on exit, even on an error."""
    token = _CALLBACK.set(callback)
    try:
        yield
    finally:
        _CALLBACK.reset(token)


def _send(callback: Callback, event: str, name: str) -> None:
    try:
        callback(event, name)
    except Exception:  # noqa: BLE001  progress fails open: the answer matters, the event does not
        pass


@contextmanager
def stage(name: str) -> Iterator[None]:
    """Report ``name`` as started now and finished when the block ends. No callback: nothing."""
    callback = _CALLBACK.get()
    if callback is None:
        yield
        return
    _send(callback, "started", name)
    try:
        yield
    finally:
        _send(callback, "finished", name)
