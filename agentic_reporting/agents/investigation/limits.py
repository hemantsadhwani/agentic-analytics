"""The bounds of one investigation: model calls, cost and time, across all its threads.

    caps = limits.caps()                       # the playbook's caps, env overrides applied
    meter = Meter(caps)
    planner = Metered(provider, meter)         # every model call goes through the meter
    result, late = bounded(work, timeout=meter.task_timeout())

* **Meter.** One lock; counts calls, tokens and cost from every thread. ``check()`` runs before
  each model call and raises ``CapReached`` when the calls or the dollars are used up or the
  hard stop has passed. Only responses are charged (as ``budget.py``): a call that raised has
  no cost figure. Enforcement is before the call, so a run can pass the dollar cap by at most
  the calls already in flight.
* **bounded.** Runs one task on its own thread and waits at most ``timeout``. A task that is
  late is reported as failed and its result is ignored when it arrives; its thread runs on
  (Python cannot stop a thread) but the meter refuses its next model call after the hard stop,
  and its progress events are dropped once the task is closed.

Caps and the environment variables that override them:

=====================  ===================================  =======
cap                    env                                  default
=====================  ===================================  =======
tasks_per_round        INVESTIGATE_MAX_TASKS                6
rounds                 INVESTIGATE_MAX_ROUNDS               2
model_calls            INVESTIGATE_MAX_CALLS                16
usd                    INVESTIGATE_MAX_USD                  0.02
task_seconds           INVESTIGATE_TASK_SECONDS             15
writer_start_seconds   INVESTIGATE_WRITER_START_SECONDS     60
hard_stop_seconds      INVESTIGATE_HARD_STOP_SECONDS        75
daily_investigations   INVESTIGATE_DAILY_MAX                60
=====================  ===================================  =======
"""

from __future__ import annotations

import contextvars
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.investigation.playbook import Caps, Playbook, load
from agentic_reporting.core import progress, tracing

ENV = {"tasks_per_round": "INVESTIGATE_MAX_TASKS", "rounds": "INVESTIGATE_MAX_ROUNDS",
       "model_calls": "INVESTIGATE_MAX_CALLS", "usd": "INVESTIGATE_MAX_USD",
       "task_seconds": "INVESTIGATE_TASK_SECONDS",
       "writer_start_seconds": "INVESTIGATE_WRITER_START_SECONDS",
       "hard_stop_seconds": "INVESTIGATE_HARD_STOP_SECONDS",
       "daily_investigations": "INVESTIGATE_DAILY_MAX"}


def caps(pb: Playbook | None = None) -> Caps:
    """The playbook's caps with any environment override applied (and validated again)."""
    values = (pb or load()).rules.caps.model_dump()
    for name, var in ENV.items():
        if (raw := os.environ.get(var)) not in (None, ""):
            values[name] = int(float(raw)) if isinstance(values[name], int) else float(raw)
    return Caps.model_validate(values)


class CapReached(Exception):  # noqa: N818  (the name says what happened, like ProviderUnavailable)
    """A model call was refused: the run's calls, dollars or time are used up."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind            # calls | usd | deadline


@dataclass(frozen=True)
class CallUsage:
    """What one charged model call used: calls made (a retry inside the provider counts),
    tokens in and out, dollars, and milliseconds."""
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    ms: int = 0


class Meter:
    """Model calls, tokens and cost of one investigation, from any thread."""

    def __init__(self, c: Caps, clock: Callable[[], float] = time.monotonic) -> None:
        self.caps, self.clock = c, clock
        self.start = clock()
        self._lock = threading.Lock()
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.log: list[dict[str, Any]] = []      # one entry per charged call

    def elapsed(self) -> float:
        return self.clock() - self.start

    def remaining(self) -> float:
        return self.caps.hard_stop_seconds - self.elapsed()

    def task_timeout(self) -> float:
        return max(0.0, min(self.caps.task_seconds, self.remaining()))

    def check(self) -> None:
        """Raise ``CapReached`` if no more model calls are allowed."""
        with self._lock:
            if self.calls >= self.caps.model_calls:
                raise CapReached("calls", f"{self.calls} of {self.caps.model_calls} model calls "
                                          "used")
            if self.cost_usd >= self.caps.usd:
                raise CapReached("usd", f"${self.cost_usd:.4f} of ${self.caps.usd:.4f} spent")
        if self.remaining() <= 0:
            raise CapReached("deadline", f"the {self.caps.hard_stop_seconds:.0f} s limit passed")

    def charge(self, who: str, model: str, usage: CallUsage) -> None:
        """Count one call's usage, and log it under ``who`` and ``model``."""
        usd = float(usage.cost_usd or 0.0)
        with self._lock:
            self.calls += usage.calls
            self.input_tokens += usage.input_tokens
            self.output_tokens += usage.output_tokens
            self.cost_usd += usd
            self.log.append({"who": who, "model": model, "calls": usage.calls,
                             "input_tokens": usage.input_tokens,
                             "output_tokens": usage.output_tokens, "cost_usd": round(usd, 8),
                             "ms": usage.ms})

    def add_cost(self, who: str, usd: float) -> None:
        """A cost with no model call (a query embedding)."""
        if usd:
            with self._lock:
                self.cost_usd += float(usd)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {"model_calls": self.calls, "input_tokens": self.input_tokens,
                    "output_tokens": self.output_tokens, "cost_usd": round(self.cost_usd, 8),
                    "ms": int(self.elapsed() * 1000), "calls": list(self.log)}


class Metered:
    """A provider whose every call is checked against and charged to ``meter``. The name and
    model are the inner provider's, so anything that reads them sees no difference."""

    def __init__(self, inner: Any, meter: Meter, who: str = "") -> None:
        self.inner, self.meter, self.who = inner, meter, who
        self.name = getattr(inner, "name", "?")
        self.model = getattr(inner, "model", "?")
        if callable(getattr(inner, "pick_tool", None)):
            self.pick_tool = self._pick_tool

    def _who(self) -> str:
        return self.who or progress.current_task() or "run"

    def complete(self, **kw: Any) -> Any:
        self.meter.check()
        t0 = time.perf_counter()
        with tracing.using(agent="investigation"):
            resp = self.inner.complete(**kw)
        usage = CallUsage(int(getattr(resp, "api_calls", 1) or 1), resp.input_tokens,
                          resp.output_tokens, resp.cost_usd, int((time.perf_counter() - t0) * 1000))
        self.meter.charge(self._who(), f"{self.name}/{self.model}", usage)
        return resp

    def _pick_tool(self, **kw: Any) -> Any:
        self.meter.check()
        with tracing.using(agent="investigation"):
            got = self.inner.pick_tool(**kw)
        self.meter.charge(self._who(), f"{self.name}/{self.model}",
                          CallUsage(1, got.input_tokens, got.output_tokens, got.cost_usd))
        return got


def bounded(fn: Callable[[], Any], timeout: float, name: str = "investigate-task"
            ) -> tuple[Any, BaseException | None, bool]:
    """Run ``fn`` on its own thread with this thread's context; wait at most ``timeout`` s.
    Returns ``(value, error, late)``. When late, the thread's later progress events are
    dropped, so a closed task never reports a step."""
    closed = threading.Event()
    outer = progress._CALLBACK.get()          # the stage callback, to be gated in the worker
    box: dict[str, Any] = {}
    done = threading.Event()

    def gated(event: str, stage: str) -> None:
        if outer is not None and not closed.is_set():
            outer(event, stage)

    def run() -> Any:
        with progress.reporting(gated if outer is not None else None):
            return fn()

    ctx = contextvars.copy_context()

    def target() -> None:
        try:
            box["value"] = ctx.run(run)
        except BaseException as e:  # noqa: BLE001  reported to the caller, never raised here
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=target, name=name, daemon=True).start()
    finished = done.wait(max(0.0, timeout))
    if not finished:
        closed.set()
        return None, None, True
    return box.get("value"), box.get("error"), False
