"""What the chat core reports while it works, as AG-UI events. Everything that starts is closed."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_reporting.agents.sales_chat.blocks import AnswerState
from agentic_reporting.api.demo_api import log
from agentic_reporting.api.service.agui_protocol import (
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    SubagentErrorEvent,
    SubagentFinishedEvent,
    SubagentStartedEvent,
)


class StreamProgress:
    """Turns the core's progress items into AG-UI events, on the event loop, one item at a time.

    Items (put on the queue by the callbacks, from any thread, in the order each thread sent them):
    ``("stage", "started" | "finished", name, task_id | None)`` and ``("update", kind, data)``.

    * ``live`` False (the page did not opt in): stages become untagged ``STEP_*`` pairs, exactly as
      before; updates are ignored (none are sent: the stream sets no update callback then).
    * ``live`` True: ``task_started`` / ``task_finished`` become ``SUBAGENT_STARTED`` and
      ``SUBAGENT_FINISHED`` (``SUBAGENT_ERROR`` when ``ok`` is false); a stage inside a task carries
      that task's ``subagentRunId``; an ``investigation`` update becomes a ``STATE_SNAPSHOT`` built
      by ``snapshot`` (a snapshot that fails to build is skipped and logged, never fatal).

    **Everything that starts is closed.** A task that passes its time limit is closed by the core
    while one of its steps may still be open (its late events are dropped there), so a finished
    sub-agent closes its own open steps first, and ``close()`` ends whatever is still open when the
    core returns. A step of a sub-agent that already ended is dropped (it can only be a late one).
    """

    def __init__(self, run_id: str, live: bool = False,
                 snapshot: Callable[[dict[str, Any]], AnswerState] | None = None) -> None:
        self.run_id, self.live, self.snapshot = str(run_id), live, snapshot
        self.subagents: dict[str, tuple[str, str]] = {}     # task id -> (open sub-agent run id, label)
        self.starts: dict[str, int] = {}                     # task id -> times started
        self.steps: list[tuple[str | None, str]] = []        # open steps: (sub-agent run id, name)
        self.snapshots = 0

    @staticmethod
    def _step(started: bool, name: str, sub: str | None) -> Any:
        kw: dict[str, Any] = {"step_name": name}
        if sub is not None:
            kw["subagent_run_id"] = sub
        return StepStartedEvent(**kw) if started else StepFinishedEvent(**kw)

    def _close_steps(self, sub: str | None, everything: bool = False) -> list[Any]:
        out = []
        for i in range(len(self.steps) - 1, -1, -1):
            owner, name = self.steps[i]
            if everything or owner == sub:
                del self.steps[i]
                out.append(self._step(False, name, owner))
        return out

    def feed(self, item: tuple[Any, ...]) -> list[Any]:
        """The protocol events for one progress item: none for an item that changes nothing."""
        if item[0] == "stage":
            _, event, name, task = item
            return self._feed_stage(event, name, task)
        _, kind, data = item
        if not self.live or not isinstance(data, dict):
            return []
        if kind == "investigation":
            return self._feed_snapshot(data)
        return self._feed_task(kind, data)

    def _feed_stage(self, event: str, name: str, task: str | None) -> list[Any]:
        """A step started or finished; inside a live task it carries the task's sub-agent id."""
        sub = None
        if self.live and task is not None:
            if task not in self.subagents:
                return []                        # a late step of a task that already ended
            sub = self.subagents[task][0]
        if event == "started":
            self.steps.append((sub, name))
            return [self._step(True, name, sub)]
        for i in range(len(self.steps) - 1, -1, -1):
            if self.steps[i] == (sub, name):
                del self.steps[i]
                return [self._step(False, name, sub)]
        return []                                # nothing open by that name: nothing to close

    def _feed_snapshot(self, data: dict[str, Any]) -> list[Any]:
        """The investigation so far as a ``working`` snapshot; none when it fails to build."""
        if self.snapshot is None:
            return []
        try:
            state = self.snapshot(data)
        except Exception as e:  # noqa: BLE001  a progress snapshot never fails the run
            log({"event": "agui_snapshot_skipped", "error": type(e).__name__,
                 "message": str(e)[:200]})
            return []
        self.snapshots += 1
        return [StateSnapshotEvent(snapshot=state.model_dump())]

    def _feed_task(self, kind: str, data: dict[str, Any]) -> list[Any]:
        """A task started (a new sub-agent; one the same task left open is ended first) or
        finished."""
        task = str(data.get("task_id") or "")
        label = str(data.get("label") or data.get("agent") or "A task")
        if kind == "task_started" and task:
            out = self._end(task, ok=False, why="started again before it ended") \
                if task in self.subagents else []
            self.starts[task] = self.starts.get(task, 0) + 1
            n = self.starts[task]
            sub = f"{self.run_id}:{task}" + (f":{n}" if n > 1 else "")
            self.subagents[task] = (sub, label)
            return [*out, SubagentStartedEvent(subagent_run_id=sub,
                                               name=str(data.get("agent") or "agent"),
                                               description=label)]
        if kind == "task_finished" and task in self.subagents:
            return self._end(task, ok=bool(data.get("ok")))
        return []

    def _end(self, task: str, ok: bool, why: str = "did not finish") -> list[Any]:
        sub, label = self.subagents.pop(task)
        out = self._close_steps(sub)
        if ok:
            out.append(SubagentFinishedEvent(subagent_run_id=sub))
        else:
            out.append(SubagentErrorEvent(subagent_run_id=sub, message=f"{label} {why}.",
                                          code="task_failed"))
        return out

    def close(self) -> list[Any]:
        """End everything still open when the core returned: steps first, then sub-agents."""
        out: list[Any] = []
        for task in list(self.subagents):
            out += self._end(task, ok=False, why="ended without reporting an end")
        return out + self._close_steps(None, everything=True)
