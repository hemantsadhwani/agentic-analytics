"""One AG-UI run: real steps as they happen, then the checked answer as blocks (ADR-0031)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import Any

from fastapi.responses import StreamingResponse

from agentic_reporting.agents.sales_chat.blocks import AnswerState
from agentic_reporting.api.demo_api import log
from agentic_reporting.api.service.agui_progress import StreamProgress
from agentic_reporting.api.service.agui_protocol import (
    EventEncoder,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateSnapshotEvent,
)
from agentic_reporting.api.service.edge import Edge
from agentic_reporting.api.service.replies import KEEPALIVE_S, flush_traces
from agentic_reporting.core import progress


@dataclass(frozen=True)
class AguiTurn:
    """One AG-UI run. ``work`` runs on the chat core's thread and returns (status, body);
    ``to_state`` turns a 200 body into blocks. ``live_state``: the page opted in to live
    progress (``wants_progress``) and this builds the ``working`` snapshots; None: no live
    progress."""
    inp: Any
    work: Callable[[], tuple[int, dict[str, Any]]]
    to_state: Callable[[dict[str, Any]], AnswerState]
    live_state: Callable[[dict[str, Any]], AnswerState] | None = None


class ProgressRelay:
    """The core's progress callbacks: each item crosses to the event loop's queue with
    ``call_soon_threadsafe``, from whichever thread sent it (an investigation reports from its
    task threads too: each thread's items keep their order)."""

    def __init__(self, loop: asyncio.AbstractEventLoop,
                 queue: asyncio.Queue[tuple[Any, ...] | None]) -> None:
        self.loop, self.queue = loop, queue

    def on_stage(self, event: str, name: str) -> None:   # the core's thread, or a task's thread
        """A stage started or finished."""
        self.loop.call_soon_threadsafe(self.queue.put_nowait,
                                       ("stage", event, name, progress.current_task()))

    def on_update(self, kind: str, data: dict[str, Any]) -> None:     # any thread of the run
        """A task started or finished, or the investigation has new findings."""
        self.loop.call_soon_threadsafe(self.queue.put_nowait, ("update", kind, data))


def run_reported(turn: AguiTurn, relay: ProgressRelay) -> tuple[int, dict[str, Any]]:
    """The turn's work with the relay listening: to stages always, to updates only when live."""
    live = turn.live_state is not None
    with progress.reporting(relay.on_stage), progress.updates(relay.on_update if live else None):
        return turn.work()


def agui_stream(edge: Edge, turn: AguiTurn) -> StreamingResponse:
    """``turn.work`` runs on the chat core's thread with a progress callback set; each stage the
    core reports crosses to the event loop (``ProgressRelay``). The answer is turned into blocks
    only after the core returned it, checked.

    With ``turn.live_state`` the core's task events and state updates are also sent, as
    sub-agent events and ``working`` snapshots built by it (``StreamProgress``). None: today's
    stream exactly."""
    encoder = EventEncoder()
    return StreamingResponse(agui_events(edge, turn, encoder), media_type=encoder.get_content_type(),
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


async def agui_events(edge: Edge, turn: AguiTurn, encoder: Any) -> AsyncIterator[str]:
    """``RUN_STARTED``, the core's progress as it happens, then the checked answer or one
    ``RUN_ERROR``."""
    queue: asyncio.Queue[tuple[Any, ...] | None] = asyncio.Queue()
    relay = ProgressRelay(asyncio.get_running_loop(), queue)
    tracker = StreamProgress(turn.inp.run_id, live=turn.live_state is not None, snapshot=turn.live_state)
    yield encoder.encode(RunStartedEvent(thread_id=turn.inp.thread_id, run_id=turn.inp.run_id))
    job = asyncio.ensure_future(edge.on_core(run_reported, turn, relay))
    # Scheduled after every event the run's threads sent before the core returned (the
    # task threads are joined first; same loop, FIFO), so it comes last. A late thread's
    # event after it is dropped; StreamProgress closes what it left open.
    job.add_done_callback(lambda _: queue.put_nowait(None))
    async for line in progress_lines(queue, tracker, encoder):
        yield line
    for event in tracker.close():
        yield encoder.encode(event)
    for line in answer_lines(job, turn, encoder):
        yield line


async def progress_lines(queue: asyncio.Queue[tuple[Any, ...] | None], tracker: StreamProgress,
                         encoder: Any) -> AsyncIterator[str]:
    """Each progress item as protocol events as it arrives, and a keep-alive comment while the
    core works; ends at the None put on the queue when the core returned."""
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
        except TimeoutError:
            yield ": working\n\n"
            continue
        if item is None:
            return
        for event in tracker.feed(item):
            yield encoder.encode(event)


def answer_lines(job: asyncio.Future[Any], turn: AguiTurn, encoder: Any) -> Iterator[str]:
    """The run's last events: the checked answer as one ``STATE_SNAPSHOT`` and ``RUN_FINISHED``,
    or one ``RUN_ERROR`` (a failure, or the core's own refusal: paused, bad input, budget)."""
    try:
        code, body = job.result()
        state = turn.to_state(body) if code == 200 else None
    except Exception as e:  # noqa: BLE001  one plain error event; details go to the log
        log({"event": "agui_failed", "error": type(e).__name__, "message": str(e)[:200]})
        yield encoder.encode(RunErrorEvent(message="The assistant could not answer this.",
                                           code="internal"))
        return
    finally:
        flush_traces()
    if state is None:              # the core's own refusal: paused, bad input, budget
        yield encoder.encode(RunErrorEvent(message=str(body.get("message") or body.get("error")),
                                           code=str(body.get("error") or code)))
        return
    yield encoder.encode(StateSnapshotEvent(snapshot=state.model_dump()))
    yield encoder.encode(RunFinishedEvent(thread_id=turn.inp.thread_id, run_id=turn.inp.run_id))
