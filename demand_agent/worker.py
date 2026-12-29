"""The worker: one review, from the agent's own data, every number by code.

    handler({"task_id": "...", "trace_id": "..."})     # the worker Lambda, started by the front door

The front door stores a SUBMITTED task and starts this function asynchronously. Then:

1. **Its own data decides the refusals**, never the request: the forecast store (S3 → /tmp)
   must hold the series (``unknown_series``), the series must be long enough for a model to
   forecast it (``too_short``), the store must hold a one-month-ahead forecast for that month
   (``no_record``), and the actual must have fallen OUTSIDE the 80% band (``inside_band``).
   A refusal sets the task REJECTED with the ``Refusal`` part.
2. WORKING: "Reading the sales history". The warehouse (S3 → /tmp) becomes the demand panel as
   of the store's own month. **Integrity check 1:** its hash must equal the store run's
   ``data_hash``; else FAILED ("the sales history changed since the forecast was made").
3. Every model is re-tested with the same rolling-origin backtest as the pipeline, one model
   at a time, with one status write each ("Re-testing model 3 of 8: auto_ets"). The two slow
   families run split across processes, with the same numbers (``retest.py``).
4. **Integrity check 2:** the champion's re-tested one-month-ahead forecast for the month must
   match the store's p50 (within 1 unit or 0.5%). The agent proves it can reproduce its own
   forecast before it judges it; else FAILED.
5. The verdict by code (``verdict.py``), the note by a model, checked (``note.py``).
6. The verdict as ONE artifact (``forecast-review``), and the ending by a fixed rule
   (``rules.SIGN_OFF``), in the same write. A verdict that asks for a model review ("raise
   this series at the next model review") ends INPUT_REQUIRED: a demand planner must approve
   or decline it. "Keep" and "watch" ask for nothing, so the agent ends those COMPLETED
   itself, with no sign-off (the artifact's ``sign_off`` stays empty).

Every write is conditional (``ReviewStore.move``): a task canceled or finished meanwhile is
never overwritten, and a state never moves backwards; the worker then stops. An unexpected
error gets ONE retry of the whole review (Lambda's own retries are off), then FAILED with a
short plain message. Every step logs one JSON line with the caller's ``trace_id``.

The worker never changes a production forecast: it reads the store and the warehouse only.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from a2a.types import Task, TaskState, TaskStatus

import agentic_reporting.core.tracing as tracing
from demand_agent import rules
from demand_agent import verdict as v
from demand_agent.contracts import Basis, Refusal, ReviewVerdict
from demand_agent.events import log, short_error
from demand_agent.note import Written, write_note
from demand_agent.parts import agent_message, metadata, verdict_artifact
from demand_agent.retest import SPLIT, retest, worker_count
from demand_agent.taskstore import DynamoTable, ReviewStore
from forecasting import models as fmodels
from forecasting.backtest import run_backtest
from forecasting.contracts import LOWER_Q, MIN_HISTORY, UPPER_Q, level_of
from forecasting.models import ModelFn
from forecasting.panel import data_hash, load_panel
from forecasting.scoring import level_frame
from forecasting.store import open_ro, run_meta

S = TaskState
BAND_LEVEL = round(100 * (UPPER_Q - LOWER_Q))           # p10 to p90: an 80% band
READY = ("The review is ready. It asks for a model review, so a demand planner must approve or "
         "decline it.")
DONE = "The review is complete. It asks for no model review, so no sign-off is needed."
FAILED_TWICE = "The review failed twice and was stopped. Nothing was changed; ask again later."
DEFAULT_MODEL = "google.gemma-3-12b-it"
AGENT_NAME = "demand-planner"          # this agent, as the trace names it

Retest = Callable[[pd.DataFrame, str, ModelFn], pd.DataFrame]


def retest_one(panel: pd.DataFrame, name: str, fn: ModelFn) -> pd.DataFrame:
    """One model through the pipeline's own backtest (every origin, every step), in this
    process. ``retest.retest`` gives the same frame sooner; this is what it is checked against."""
    return run_backtest(panel, {name: fn})


@dataclass
class WorkerDeps:
    store: ReviewStore
    forecast_store: Callable[[], Path | None]     # the local copy of the forecast store
    warehouse: Callable[[], Path | None]          # the local copy of the warehouse
    provider: Callable[[], Any]                   # the note's model, built when first needed
    retest: Retest = retest
    models: Callable[[], dict[str, ModelFn]] = lambda: fmodels.select("all")
    clock: Callable[[], float] = time.monotonic


class Stop(Exception):
    """The task was canceled or finished elsewhere: write nothing more."""


class Failed(Exception):
    """A known failure (no data, an integrity check): FAILED with this message, no retry."""


class Rejected(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.code)
        self.refusal = refusal


def _status(task: Task, state: int, *, text: str | None = None,
            refusal: Refusal | None = None) -> None:
    task.status.CopyFrom(TaskStatus(state=state))
    task.status.message.CopyFrom(agent_message(task.id, task.context_id, text=text, data=refusal))
    task.status.timestamp.FromDatetime(datetime.now(UTC))


class Review:
    def __init__(self, task_id: str, trace_id: str | None, deps: WorkerDeps) -> None:
        self.task_id, self.trace, self.deps = task_id, trace_id, deps
        self.task: Task | None = None

    def write(self, state: int, **message: Any) -> None:
        assert self.task is not None
        _status(self.task, state, **message)
        if not self.deps.store.move(self.task):
            raise Stop("the task was canceled or finished meanwhile")

    def log(self, event: str, **fields: Any) -> None:
        log(f"worker_{event}", self.trace, self.task_id, **fields)

    def run(self) -> str:
        started = self.deps.clock()
        task = self.deps.store.load(self.task_id)
        if task is None or task.status.state not in (S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING):
            raise Stop("the task is gone or no longer waiting for the worker")
        self.task, md = task, metadata(task)
        self.trace = self.trace or md.get("traceId")
        series, period = str(md.get("seriesId", "")), str(md.get("period", ""))
        self.log("started", series=series, period=period)

        path = self.deps.forecast_store()
        if path is None:
            raise Failed("The forecast store is not available yet, so nothing was reviewed.")
        with closing(open_ro(path)) as conn:
            meta = run_meta(conn)
            own, record = self.refusals(conn, series, period)

        self.write(S.TASK_STATE_WORKING, text="Reading the sales history")
        db = self.deps.warehouse()
        if db is None:
            raise Failed("The sales history is not available, so nothing was reviewed.")
        with tracing.observation("data_hash", as_type="guardrail"):
            panel, _ = load_panel(db, meta["as_of"])
            if data_hash(panel) != meta["data_hash"]:
                raise Failed("The sales history changed since the forecast was made, so the "
                             "review was stopped.")

        chosen = self.deps.models()
        frames = []
        retest_started = self.deps.clock()
        for i, (name, fn) in enumerate(chosen.items(), 1):
            self.write(S.TASK_STATE_WORKING, text=f"Re-testing model {i} of {len(chosen)}: {name}")
            with tracing.observation("backtest", as_type="tool", metadata={"model": name}):
                frames.append(self.deps.retest(panel, name, fn))
        retest_seconds = round(self.deps.clock() - retest_started, 1)
        frame = level_frame(pd.concat(frames, ignore_index=True), level_of(own))
        rows = frame[frame["series_id"] == own]

        champion = str(meta["model_name"])
        with tracing.observation("reproduce_forecast", as_type="guardrail"):
            mine = rows[(rows["model_name"] == champion) & (rows["step"] == 1)
                        & (rows["period"] == period)]
            if len(mine) != 1 or abs(float(mine["yhat"].iloc[0]) - record.forecast_p50) > max(
                    rules.MATCH_UNITS, rules.MATCH_SHARE * abs(record.forecast_p50)):
                raise Failed("The agent could not reproduce its own stored forecast for this "
                             "month, so it does not judge it.")

        with tracing.observation("verdict", metadata={"by": "code"}):
            c = v.compute(rows, champion, period, fmodels.BASELINES, list(chosen))
            reasons = v.reasons(period, record, champion, c)
            tracing.annotate(verdict=c.verdict)
        with tracing.observation("note"):
            note = self.note(v.facts(own, period, record, champion, c),
                             c.verdict, v.allowed_numbers(period, record, c), reasons)
            tracing.annotate(source=note.source, attempts=len(note.attempts))
        verdict = ReviewVerdict(
            review_id=task.id, series_id=own, period=period, record=record, champion=champion,
            best_other=c.best_other, gain_pct=c.gain_pct, models=c.models, miss=c.miss,
            verdict=c.verdict, reasons=reasons, note=note.text, note_source=note.source,
            basis=Basis(store_run_id=str(meta["run_id"]),
                        trained_through=str(meta["trained_through"]),
                        data_hash=str(meta["data_hash"]), git_commit=str(meta["git_commit"]),
                        origins=c.origins, models=list(chosen)),
            model_calls=note.calls, cost_usd=round(note.cost_usd, 6),
            seconds=round(self.deps.clock() - started, 1),
            requested_by=str(md.get("requestedBy", "")))
        del task.artifacts[:]
        task.artifacts.append(verdict_artifact(verdict))
        waits = c.verdict in rules.SIGN_OFF
        end = S.TASK_STATE_INPUT_REQUIRED if waits else S.TASK_STATE_COMPLETED
        self.write(end, text=READY if waits else DONE)
        self.log("ready", verdict=c.verdict, sign_off="planner" if waits else "none",
                 note_source=note.source, model_calls=note.calls,
                 cost_usd=verdict.cost_usd, seconds=verdict.seconds,
                 retest_seconds=retest_seconds, note_attempts=len(note.attempts))
        return S.Name(end)

    def refusals(self, conn: sqlite3.Connection, series: str, period: str) -> tuple[str, Any]:
        """The data-dependent refusals, decided from the store alone. Returns the store's own
        series id and the month's record."""
        srow = conn.execute("SELECT series_id, status FROM series WHERE series_id = ?",
                            (series,)).fetchone()
        if srow is None:
            raise Rejected(Refusal(code="unknown_series",
                                   message="The agent's forecast store has no such series."))
        own = str(srow[0])
        if srow[1] != "ok":
            raise Rejected(Refusal(code="too_short", message=(
                f"This series has under {MIN_HISTORY} months of history, so no model forecasts "
                "it; there is no model forecast to review.")))
        hrow = conn.execute("SELECT p10, p50, p90, actual FROM forecast_history WHERE "
                            "series_id = ? AND period = ? AND step = 1", (own, period)).fetchone()
        if hrow is None:
            raise Rejected(Refusal(code="no_record", message=(
                "The agent's store holds no one-month-ahead forecast for that month of this "
                "series.")))
        record = v.record_of(*hrow[:4], band_level=BAND_LEVEL)
        if record.inside_band:
            raise Rejected(Refusal(code="inside_band", message=(
                f"The agent's own record says the actual, {v.units(record.actual)} units, fell "
                f"inside the {BAND_LEVEL}% band ({v.units(record.p10)} to {v.units(record.p90)}); "
                "there is no miss to review.")))
        return own, record

    def note(self, facts: dict[str, Any], verdict: str, allowed: set[str],
             reasons: list[str]) -> Written:
        try:
            provider = self.deps.provider()
        except Exception as exc:  # noqa: BLE001  no model: the code's lines are the note
            self.log("note_model_unavailable", error=short_error(exc))
            return Written(text=" ".join(reasons), source="code",
                           attempts=[{"error": short_error(exc)}])
        return write_note(provider, facts, verdict, allowed, reasons)


def finish(store: ReviewStore, task_id: str, state: int, *, text: str | None = None,
           refusal: Refusal | None = None) -> bool:
    """Set a final state on the stored task (re-read first), if it may still move there."""
    task = store.load(task_id)
    if task is None:
        return False
    _status(task, state, text=text, refusal=refusal)
    return store.move(task)


def _stored_trace(store: ReviewStore, task_id: str) -> str | None:
    """The caller's trace id as the front door stored it, for an event that did not carry it."""
    try:
        task = store.load(task_id)
    except Exception:  # noqa: BLE001  a log field is never worth failing a review over
        return None
    return metadata(task).get("traceId") if task is not None else None


def review(task_id: str, trace_id: str | None, deps: WorkerDeps) -> str:
    """One review with one retry. Returns the state it left the task in (or ``stopped``)."""
    trace_id = trace_id or _stored_trace(deps.store, task_id)
    for attempt in (1, 2):
        try:
            return Review(task_id, trace_id, deps).run()
        except Stop as s:
            log("worker_stopped", trace_id, task_id, why=str(s))
            return "stopped"
        except Rejected as r:
            done = finish(deps.store, task_id, S.TASK_STATE_REJECTED, refusal=r.refusal)
            log("worker_rejected", trace_id, task_id, code=r.refusal.code, written=done)
            return "TASK_STATE_REJECTED"
        except Failed as f:
            done = finish(deps.store, task_id, S.TASK_STATE_FAILED, text=str(f))
            log("worker_failed", trace_id, task_id, why=str(f), written=done)
            return "TASK_STATE_FAILED"
        except Exception as exc:  # noqa: BLE001  retried once, then a plain FAILED
            log("worker_error", trace_id, task_id, attempt=attempt, error=short_error(exc))
    done = finish(deps.store, task_id, S.TASK_STATE_FAILED, text=FAILED_TWICE)
    log("worker_failed", trace_id, task_id, why="failed twice", written=done)
    return "TASK_STATE_FAILED"


def run_event(event: dict[str, Any], deps: WorkerDeps) -> str:
    """One review, as the front door's event asks for it. The event's ``traceparent`` (the
    door's span) makes this run part of the caller's trace, later and in another function."""
    task_id = str(event.get("task_id") or "")
    with tracing.remote(event.get("traceparent")), tracing.observation(
            AGENT_NAME, as_type="agent", kind="consumer",
            metadata={"task": task_id, "part": "worker"}):
        state = review(task_id, event.get("trace_id"), deps)
        tracing.annotate(state=state)
    return state


# --- the Lambda -----------------------------------------------------------------------------------

_DEPS: WorkerDeps | None = None


def cloud_deps() -> WorkerDeps:
    """S3 copies in /tmp (re-downloaded only when the object's ETag changes), the task table,
    and the Converse provider on ``DEMAND_MODEL``. Built once per container."""
    global _DEPS
    if _DEPS is None:
        from forecasting.remote_store import S3Object, StoreCache

        bucket = os.environ["ARTIFACTS_BUCKET"]
        work = Path(os.environ.get("WORK_DIR", "/tmp/demand"))
        forecast_key = os.environ.get("FORECAST_KEY", "forecast/forecast_store.sqlite")
        warehouse_key = os.environ.get("DATA_KEY", "data/adventureworks.sqlite")
        forecast = StoreCache(S3Object(bucket, forecast_key), work / "forecast_store.sqlite",
                              check_seconds=0)
        warehouse = StoreCache(S3Object(bucket, warehouse_key), work / "warehouse.sqlite",
                               check_seconds=0)

        def provider() -> Any:
            from agentic_reporting.core.providers import get_provider
            return get_provider("bedrock-converse", os.environ.get("DEMAND_MODEL") or DEFAULT_MODEL)

        _DEPS = WorkerDeps(store=ReviewStore(DynamoTable(os.environ["DEMAND_TABLE"])),
                           forecast_store=forecast.current, warehouse=warehouse.current,
                           provider=provider)
    return _DEPS


def retest_check(deps: WorkerDeps, compare: bool = False) -> dict[str, Any]:
    """Time the re-test on this function's own data: no task, no write, no model call.

        {"check": "retest"}                      # seconds per model, as a review runs them
        {"check": "retest", "compare": true}     # also each split model in ONE process, and
                                                 # whether the two frames are equal

    The measure behind every "a review takes N seconds" in the docs, and the proof on Lambda
    itself that the split re-test gives the plain one's numbers. Only a caller with
    ``lambda:InvokeFunction`` on the worker can send it (the front door never does)."""
    started = deps.clock()
    path, db = deps.forecast_store(), deps.warehouse()
    if path is None or db is None:
        return {"check": "retest", "ok": False, "why": "the store or the warehouse is missing"}
    with closing(open_ro(path)) as conn:
        meta = run_meta(conn)
    panel, _ = load_panel(db, meta["as_of"])
    out: dict[str, Any] = {"check": "retest", "cpus": os.cpu_count(), "workers": worker_count(),
                           "data_hash_matches": data_hash(panel) == meta["data_hash"],
                           "load_seconds": round(deps.clock() - started, 1),
                           "seconds": {}, "rows": 0}
    if compare:
        out |= {"one_process_seconds": {}, "equal": {}}
    for name, fn in deps.models().items():
        t = deps.clock()
        frame = deps.retest(panel, name, fn)
        out["seconds"][name] = round(deps.clock() - t, 2)
        out["rows"] += len(frame)
        if compare and name in SPLIT:
            t = deps.clock()
            plain = retest_one(panel, name, fn)
            out["one_process_seconds"][name] = round(deps.clock() - t, 2)
            out["equal"][name] = bool(frame.equals(plain))
    out["retest_seconds"] = round(sum(out["seconds"].values()), 1)
    out["ok"] = out["data_hash_matches"] and all(out.get("equal", {}).values())
    log("worker_retest_check", None, None, **{k: v for k, v in out.items() if k != "check"})
    return out


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Lambda entry point (asynchronous invoke from the front door)."""
    if event.get("check") == "retest":
        return retest_check(cloud_deps(), compare=bool(event.get("compare")))
    task_id = str(event.get("task_id") or "")
    if not task_id:
        log("worker_bad_event", None, None)
        return {"task_id": None, "state": "ignored"}
    try:
        return {"task_id": task_id, "state": run_event(event, cloud_deps())}
    finally:
        tracing.flush()                    # Lambda freezes after the answer: send spans first
