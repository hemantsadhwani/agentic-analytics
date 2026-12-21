"""The split re-test gives the plain re-test's numbers (``demand_agent/retest.py``).

The claim under test: ``auto_ets`` and ``auto_arima`` fit one model per series, so forecasting
the series in groups and putting the rows back gives EXACTLY ``run_backtest``'s frame. Proved
with the real models on AdventureWorks, for two groups, six groups and one series per group
(the hardest case: a group whose only series has not started yet at an origin).

The grouping arithmetic runs on any platform (``in_turn``: the groups one after another in
this process). The processes themselves need ``fork``, so that test runs on Linux (CI and
Lambda) and skips on Windows.
"""

from __future__ import annotations

import os
import time
import warnings
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("statsforecast")
pytest.importorskip("a2a")

from demand_agent import retest as rt  # noqa: E402
from demand_agent.worker import WorkerDeps, retest_check, retest_one  # noqa: E402
from forecasting import models as fmodels  # noqa: E402
from forecasting.backtest import run_backtest  # noqa: E402
from forecasting.panel import load_panel  # noqa: E402

DB = Path(__file__).resolve().parents[1] / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.exists(), reason="needs samples/adventureworks.sqlite")


@pytest.fixture(scope="module")
def panel() -> pd.DataFrame:
    return load_panel(DB, None)[0]


@pytest.fixture(scope="module")
def plain(panel) -> dict[str, pd.DataFrame]:
    """``run_backtest`` for the two split families, once."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return {name: run_backtest(panel, {name: fmodels.MODELS[name]}) for name in rt.SPLIT}


def test_groups_hold_every_series_once_and_are_stable(panel) -> None:
    ids = sorted(panel["series_id"].unique())
    for n in (1, 2, 6, len(ids), len(ids) + 5):
        gs = rt.groups(panel, n)
        assert sorted(s for g in gs for s in g) == ids
        assert len(gs) == min(n, len(ids)) and all(gs)
        assert gs == rt.groups(panel, n)
    months = panel.groupby("series_id").size()
    first = [g[0] for g in rt.groups(panel, 6)]
    assert all(months[s] == months.max() for s in first)        # the long series are dealt first


@pytest.mark.parametrize("name", rt.SPLIT)
def test_split_in_groups_equals_the_plain_backtest(panel, plain, name) -> None:
    fn = fmodels.MODELS[name]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for n in ((2, 6) if name == "auto_ets" else (2,)):       # ARIMA once: it takes 20 s
            got = rt.split_backtest(panel, name, fn, n, runner=rt.in_turn)
            assert got.equals(plain[name]), f"{name} in {n} groups differs from run_backtest"


def test_one_series_per_group_equals_the_plain_backtest(panel, plain) -> None:
    name = "auto_ets"                                           # the quicker of the two
    n = panel["series_id"].nunique()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got = rt.split_backtest(panel, name, fmodels.MODELS[name], n, runner=rt.in_turn)
    assert got.equals(plain[name])


def test_a_global_model_must_not_be_split(panel) -> None:
    """Why ``lgbm_global`` is not in ``SPLIT``: it is one model for all series, so a group
    forecast alone gets different numbers."""
    assert "lgbm_global" not in rt.SPLIT
    fn = fmodels.MODELS["lgbm_global"]
    whole = run_backtest(panel, {"lgbm_global": fn})
    assert not rt.split_backtest(panel, "lgbm_global", fn, 2, runner=rt.in_turn).equals(whole)


def test_worker_count_follows_the_setting_and_the_platform(monkeypatch) -> None:
    monkeypatch.setattr(rt, "can_fork", lambda: True)
    monkeypatch.setattr(rt.os, "cpu_count", lambda: 2)
    monkeypatch.delenv("DEMAND_RETEST_WORKERS", raising=False)
    assert rt.worker_count() == 2
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "4")
    assert rt.worker_count() == 4
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "64")
    assert rt.worker_count() == rt.MAX_WORKERS
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "0")
    assert rt.worker_count() == 1
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "many")           # not a number: the CPUs decide
    assert rt.worker_count() == 2
    monkeypatch.setattr(rt, "can_fork", lambda: False)            # Windows: never split
    assert rt.worker_count() == 1


def test_a_failed_split_falls_back_to_one_process(panel, plain, monkeypatch, capsys) -> None:
    def boom(*a, **k):
        raise RuntimeError("a re-test process failed: boom")

    monkeypatch.setattr(rt, "worker_count", lambda: 2)
    monkeypatch.setattr(rt, "split_backtest", boom)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got = rt.retest(panel, "auto_ets", fmodels.MODELS["auto_ets"])
    assert got.equals(plain["auto_ets"])
    assert "demand_worker_retest_in_one_process" in capsys.readouterr().out

    def never(*a, **k):                                  # and this process does not try again
        raise AssertionError("no second split after a failed one")

    monkeypatch.setattr(rt, "split_backtest", never)
    assert rt.retest(panel, "auto_ets", _quick_ets).equals(
        run_backtest(panel, {"auto_ets": _quick_ets}))


def _quick_ets(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return fmodels.MODELS["naive"](train, horizon)


@pytest.fixture(autouse=True)
def _split_allowed_again(monkeypatch) -> None:
    monkeypatch.setattr(rt, "_split_failed", False)      # one test's failure is not the next one's


def test_a_quick_model_never_starts_a_process(panel, monkeypatch) -> None:
    def never(*a, **k):
        raise AssertionError("naive must not be split")

    monkeypatch.setattr(rt, "worker_count", lambda: 6)
    monkeypatch.setattr(rt, "split_backtest", never)
    got = rt.retest(panel, "naive", fmodels.MODELS["naive"])
    assert got.equals(retest_one(panel, "naive", fmodels.MODELS["naive"]))


needs_fork = pytest.mark.skipif(not rt.can_fork(), reason="needs fork (Linux: CI and Lambda)")


@needs_fork
def test_real_processes_give_the_plain_backtest(panel, plain, monkeypatch) -> None:
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "3")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name in rt.SPLIT:
            assert rt.retest(panel, name, fmodels.MODELS[name]).equals(plain[name])


PARENT = os.getpid()            # a forked child sees the same value and a different pid


def _slow_in_a_child(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    if os.getpid() != PARENT:
        time.sleep(30)
    return fmodels.MODELS["naive"](train, horizon)


def _broken_in_a_child(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    if os.getpid() != PARENT:
        raise ValueError("no forecast today")
    return fmodels.MODELS["naive"](train, horizon)


@needs_fork
def test_a_child_that_fails_or_hangs_is_an_error_and_leaves_no_process(panel, monkeypatch) -> None:
    import multiprocessing as mp

    from forecasting.backtest import cutoffs

    gs, cuts = rt.groups(panel, 3), cutoffs(panel)[:1]
    with pytest.raises(RuntimeError, match="no forecast today"):
        rt.in_processes(rt.ModelRun(panel, cuts, "x", _broken_in_a_child), gs)
    assert not mp.active_children()
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        rt.in_processes(rt.ModelRun(panel, cuts, "x", _slow_in_a_child), gs, deadline_s=0.5)
    assert not mp.active_children() and time.monotonic() - started < 20     # killed, not awaited
    monkeypatch.setenv("DEMAND_RETEST_WORKERS", "3")                         # and ``retest`` falls
    monkeypatch.setattr(rt, "SPLIT", ("x",))                                 # back to one process
    monkeypatch.setattr(rt, "DEADLINE_S", 0.5)
    got = rt.retest(panel, "x", _slow_in_a_child)
    assert got.equals(run_backtest(panel, {"x": fmodels.MODELS["naive"]}).assign(model_name="x"))


def test_the_timing_check_reads_only_and_reports_equality(panel, monkeypatch, tmp_path) -> None:
    """``{"check": "retest", "compare": true}``: seconds per model, and split == plain."""
    from demand_agent.sample import sample

    built = sample(DB)
    monkeypatch.setattr("demand_agent.worker.SPLIT", ("naive",))   # compare a quick model

    class NoStore:
        def __getattr__(self, name):
            raise AssertionError("the timing check must not touch the task table")

    quick = {k: fmodels.MODELS[k] for k in ("naive", "mean3")}
    deps = WorkerDeps(store=NoStore(), forecast_store=lambda: built.store, warehouse=lambda: DB,
                      provider=lambda: (_ for _ in ()).throw(AssertionError("no model call")),
                      models=lambda: quick)
    out = retest_check(deps, compare=True)
    assert out["ok"] and out["data_hash_matches"] and out["equal"] == {"naive": True}
    assert set(out["seconds"]) == {"naive", "mean3"} and out["rows"] > 0
    assert retest_check(WorkerDeps(store=NoStore(), forecast_store=lambda: None,
                                   warehouse=lambda: DB, provider=lambda: None))["ok"] is False
