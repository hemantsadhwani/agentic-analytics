"""Live progress from the chat core: named stages, reported as they really start and finish.

The AG-UI routes (``api/routes/chat.py``, ADR-0031) show "understood, SQL written, SQL run, checked"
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

* ``answer_cache``: looking for a kept answer (``answer_cache``; only when the cache is on)
* ``understand``: names, metric and tables from the question (``chat/routing.py``); for a forecast
  question, names and unit (``forecast_chat.forecast_answer``)
* ``rewrite``: a follow-up turned into a standalone question (``session.ask_as``, signed in)
* ``resolve_dates``: time words to exact dates, anchored on the data (``chat/sql_answer.py``)
* ``write_sql`` / ``run_sql``: the model writes the SQL; it runs read-only (``sql_writer``);
  a repair repeats the pair
* ``run_sql_earlier``: the same SQL with the second period's dates (``chat/two_periods.py``)
* ``retrieve``: hybrid search over the documents (``chat/documents.py``)
* ``list_tools`` / ``pick_tool`` / ``check_pick`` / ``call_tool``: the forecast route
  (``forecast_chat``); a repair repeats ``pick_tool`` and ``check_pick``
* ``write_cypher`` / ``run_cypher``: the graph route (``text_to_cypher.ask``)
* ``write_answer``: the model writes the words, or code fills a template
* ``check``: the number checker reads the words (``check_section``; ``rag._check``)
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any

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
    with suppress(Exception):  # progress fails open: the answer matters, the event does not
        callback(event, name)


# A stage is also a span of the trace (``tracing``, ADR-0037), whether or not a stream listens.
# These stages run a tool or a check, so they get the tool's name or the kind ``guardrail``;
# every other stage is a plain span under its own name.
_TOOLS = {"run_sql": "governed_sql", "run_sql_earlier": "governed_sql", "run_cypher": "graph_query",
          "retrieve": "document_search", "call_tool": "forecast_mcp"}
_CHECKS = {"check", "check_reading", "check_pick"}


def _span(name: str, tool: str | None) -> Any:
    from agentic_reporting.core import tracing
    if tool or name in _TOOLS:
        return tracing.observation(tool or _TOOLS[name], as_type="tool", metadata={"stage": name})
    return tracing.observation(name, as_type="guardrail" if name in _CHECKS else "span")


@contextmanager
def stage(name: str, tool: str | None = None) -> Iterator[None]:
    """Report ``name`` as started now and finished when the block ends; with no callback only
    the span is made. ``tool``: the name of the tool this stage runs, when the caller knows it
    (the forecast tool the model picked)."""
    with _span(name, tool):
        callback = _CALLBACK.get()
        if callback is None:
            yield
            return
        _send(callback, "started", name)
        try:
            yield
        finally:
            _send(callback, "finished", name)


# --- investigations (ADR-0035): tasks that run at the same time, and the run's state so far ---
#
# An investigation runs several tasks on worker threads. LangGraph copies the context into
# each thread, so ``stage`` keeps working there. Two more things cross to the stream:
#
# * ``task(...)``: marks the block as one task of one agent. Stages reported inside it belong
#   to that task: the stage callback may call ``current_task()`` (it runs on the task's own
#   thread) to tag the step. Sends ``task_started`` and ``task_finished``.
# * ``update("investigation", state)``: the whole run so far, as a ``WireInvestigation`` dump
#   (``agents/investigation/wire.py``), complete each time. Sent after the plan, when a task starts or
#   ends, and at the end.
#
# With no ``updates`` callback set (every caller except the AG-UI routes) these do nothing.

Update = Callable[[str, dict[str, Any]], None]          # (kind, data)

_UPDATES: ContextVar[Update | None] = ContextVar("agentic_reporting_progress_updates", default=None)
_TASK: ContextVar[str | None] = ContextVar("agentic_reporting_progress_task", default=None)


@contextmanager
def updates(callback: Update | None) -> Iterator[None]:
    """Send this block's task events and state updates to ``callback``. Cleared on exit."""
    token = _UPDATES.set(callback)
    try:
        yield
    finally:
        _UPDATES.reset(token)


def wants_updates() -> bool:
    """True when someone is listening; lets a caller skip building a state nobody reads."""
    return _UPDATES.get() is not None


def update(kind: str, data: dict[str, Any]) -> None:
    """Report ``kind`` with ``data``. Kinds: ``investigation`` (a complete WireInvestigation
    dump), ``task_started`` and ``task_finished`` (sent by ``task``). Fails open."""
    callback = _UPDATES.get()
    if callback is None:
        return
    with suppress(Exception):  # progress fails open: the answer matters, the event does not
        callback(kind, data)


def current_task() -> str | None:
    """The id of the task this thread is working on, or None outside a task."""
    return _TASK.get()


@contextmanager
def task(task_id: str, agent: str, label: str) -> Iterator[None]:
    """Run the block as task ``task_id`` of ``agent``. Reports ``task_started`` now and
    ``task_finished`` when the block ends (``ok`` False when it raised; the pair always closes)."""
    from agentic_reporting.core import tracing
    token = _TASK.set(task_id)
    info = {"task_id": task_id, "agent": agent, "label": label}
    update("task_started", dict(info))
    ok = True
    try:
        # One agent's task is one ``invoke_agent <agent>`` span; a task that failed ends in error.
        with tracing.observation(agent, as_type="agent", metadata={"task": task_id}):
            yield
    except BaseException:
        ok = False
        raise
    finally:
        update("task_finished", {**info, "ok": ok})
        _TASK.reset(token)
