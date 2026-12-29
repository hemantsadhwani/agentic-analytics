"""The re-test, with the two slow model families split across processes. Same numbers, sooner.

    frame = retest(panel, "auto_arima", fn)      # what ``run_backtest(panel, {name: fn})`` returns

**Where the time went (measured 16 Dec 2026, one laptop core):** all eight models, 24.8 s;
``auto_arima`` 19.7 s and ``auto_ets`` 3.8 s of it. The other six take 1.3 s together.

**Why processes and not threads.** Threads were measured first: 24 s on one thread, 29 to 31 s
on two to nine (identical numbers). The ARIMA search spends its time in Python, so it holds
the interpreter's lock and threads only take turns. A process has its own interpreter.

**Why the numbers cannot change.** ``auto_arima`` and ``auto_ets`` fit ONE model PER SERIES: a
series' forecast depends on its own history and on nothing else. So the series can be dealt
into groups, each group forecast in its own process at every backtest origin, and the rows put
back together. The origins come from the WHOLE panel (a group that starts late would otherwise
get later origins), the actuals are joined from the whole panel, and the rows are sorted as
``run_backtest`` sorts them. ``tests/demand_agent/test_demand_retest.py`` proves the frame equals
``run_backtest``'s, value for value, with the real models. ``lgbm_global`` is one model for all
series and is never split; the baselines and ``theta`` are too quick to be worth a process.

**How it runs on Lambda.** ``fork`` and one pipe per child: no pool, no queue, no semaphore
(Lambda has no ``/dev/shm``, so ``multiprocessing.Pool`` and ``ProcessPoolExecutor`` fail
there). The parent imports the model library before it forks, so no child imports it again,
and works on the first group itself. A child computes, sends one frame, and exits; it never
touches the task table, S3 or a model. The number of processes is the number of CPUs Lambda
gives the function (two up to 3,008 MB), or ``DEMAND_RETEST_WORKERS``.

**If anything goes wrong** (a child dies, an error, no answer by the deadline, a platform with
no ``fork`` such as Windows): the model is re-tested in this process, exactly as before, and
this process does not split again (what broke once would break on the next model too). The
groups hold about equal work, so a child that has not answered a minute after the parent
finished its own group is stuck, not slow. The split can make a review faster; it can never
make one fail.
"""

from __future__ import annotations

import importlib
import multiprocessing as mp
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Any

import pandas as pd

from demand_agent.events import log, short_error
from forecasting.backtest import (
    BACKTEST_COLUMNS,
    add_actuals,
    cutoffs,
    forecast_at_cutoff,
    run_backtest,
)
from forecasting.models import ModelFn

SPLIT: tuple[str, ...] = ("auto_ets", "auto_arima")    # one model per series, and slow
PRELOAD: tuple[str, ...] = ("statsforecast", "statsforecast.models")
MAX_WORKERS = 6                                        # Lambda's most CPUs (at 10,240 MB)
DEADLINE_S = 60.0          # after the parent's own group is done; a child still silent is killed
SORT = ["model_name", "cutoff", "series_id", "step"]   # run_backtest's own order

_split_failed = False      # set by the first failed split: this process re-tests in one process


@dataclass(frozen=True)
class ModelRun:
    """One model's re-test: the WHOLE panel, the WHOLE panel's origins, the model's name and
    its function. Every group of series is forecast from the same run."""

    panel: pd.DataFrame
    cuts: list[pd.Timestamp]
    name: str
    fn: ModelFn


Runner = Callable[[ModelRun, list[list[str]]], list[pd.DataFrame]]


def can_fork() -> bool:
    return "fork" in mp.get_all_start_methods()


def worker_count() -> int:
    """How many processes a split model uses: ``DEMAND_RETEST_WORKERS`` if set, else the CPUs
    this process may use; 1 (no split) where there is no ``fork``."""
    if not can_fork():
        return 1
    raw = os.environ.get("DEMAND_RETEST_WORKERS", "").strip()
    n = int(raw) if raw.isdigit() else (os.cpu_count() or 1)
    return max(1, min(n, MAX_WORKERS))


def groups(panel: pd.DataFrame, n: int) -> list[list[str]]:
    """The series dealt into at most ``n`` groups of about equal work: longest history first
    (a longer series costs more to fit), one to each group in turn. Same panel, same groups."""
    months = panel.groupby("series_id").size()
    order = sorted(months.index, key=lambda s: (-int(months[s]), str(s)))
    dealt = [order[i::n] for i in range(max(1, n))]
    return [[str(s) for s in g] for g in dealt if g]


def part(run: ModelRun, ids: list[str]) -> pd.DataFrame:
    """One group's forecasts at every origin (no actuals yet). ``run.cuts`` are the WHOLE panel's."""
    sub = run.panel[run.panel["series_id"].isin(ids)]
    return pd.concat([forecast_at_cutoff(sub, cut, run.name, run.fn) for cut in run.cuts],
                     ignore_index=True)


def in_turn(run: ModelRun, gs: list[list[str]]) -> list[pd.DataFrame]:
    """The groups one after another in this process: the split's arithmetic without a process
    (the equality test runs on any platform with this)."""
    return [part(run, ids) for ids in gs]


def _child(send: Connection, run: ModelRun, ids: list[str]) -> None:
    try:
        send.send(("ok", part(run, ids)))
    except BaseException as exc:  # noqa: BLE001  the parent decides what an error means
        send.send(("error", short_error(exc)))
    finally:
        send.close()


def _collect(recv: Connection, deadline: float) -> pd.DataFrame:
    if not recv.poll(max(0.0, deadline - time.monotonic())):
        raise TimeoutError("a re-test process did not answer in time")
    kind, value = recv.recv()                  # EOFError if the child died before it answered
    if kind != "ok":
        raise RuntimeError(f"a re-test process failed: {value}")
    return value


def in_processes(run: ModelRun, gs: list[list[str]],
                 deadline_s: float | None = None) -> list[pd.DataFrame]:
    """The first group here, every other group in a forked child. Every child is gone when
    this returns or raises."""
    for module in PRELOAD:                     # imported once, here; the children inherit it
        importlib.import_module(module)
    ctx = mp.get_context("fork")
    kids: list[tuple[Any, Connection]] = []
    try:
        for ids in gs[1:]:
            recv, send = ctx.Pipe(duplex=False)
            proc = ctx.Process(target=_child, args=(send, run, ids), daemon=True)
            proc.start()
            send.close()                       # the child holds the only writing end now
            kids.append((proc, recv))
        mine = part(run, gs[0])
        deadline = time.monotonic() + (DEADLINE_S if deadline_s is None else deadline_s)
        return [mine] + [_collect(recv, deadline) for _, recv in kids]
    finally:
        for proc, recv in kids:
            recv.close()
            if proc.is_alive():
                proc.kill()
            proc.join(5)


def split_backtest(panel: pd.DataFrame, name: str, fn: ModelFn, n: int,
                   runner: Runner = in_processes) -> pd.DataFrame:
    """``run_backtest(panel, {name: fn})`` for a one-model-per-series model, in ``n`` groups."""
    parts = runner(ModelRun(panel, cutoffs(panel), name, fn), groups(panel, n))
    frame = add_actuals(pd.concat(parts, ignore_index=True), panel)
    return frame[BACKTEST_COLUMNS].sort_values(SORT, ignore_index=True)


def retest(panel: pd.DataFrame, name: str, fn: ModelFn) -> pd.DataFrame:
    """One model through the pipeline's own backtest (every origin, every step). The two slow
    families run split across processes when there is more than one CPU; on any failure the
    model runs in this process instead."""
    global _split_failed
    n = worker_count() if name in SPLIT and not _split_failed else 1
    if n > 1:
        try:
            return split_backtest(panel, name, fn, n)
        except Exception as exc:  # noqa: BLE001  slower, never wrong: the plain backtest below
            _split_failed = True
            log("worker_retest_in_one_process", None, None, model=name, error=short_error(exc))
    return run_backtest(panel, {name: fn})
