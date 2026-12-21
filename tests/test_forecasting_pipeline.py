"""End to end on the synthetic warehouse: the CLI writes a complete, consistent store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import forecasting_synth
import pytest

from forecasting import pipeline, store


@pytest.fixture(scope="module")
def synth_db(tmp_path_factory) -> Path:
    return forecasting_synth.build(tmp_path_factory.mktemp("fc") / "synth.sqlite")


@pytest.fixture(scope="module")
def store_path(synth_db, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("fc_out")
    assert pipeline.main(["--db", str(synth_db), "--out", str(out), "--models", "baselines",
                          "--no-track"]) == 0
    return out / "forecast_store.sqlite"


def rows(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_every_table_exists_and_there_is_one_run(store_path):
    names = {r[0] for r in rows(store_path, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert names == set(store.TABLES)
    run = rows(store_path, "SELECT trained_through, as_of, model_version, horizon FROM runs")
    assert run == [("2013-11", "2013-11", "untracked", 3)]
    for table in ("series", "actuals", "forecasts", "forecast_history", "backtest_metrics",
                  "explanations"):
        assert rows(store_path, f"SELECT COUNT(*) FROM {table}")[0][0] > 0, table
    assert rows(store_path, "SELECT COUNT(*) FROM drift") == [(0,)]


def test_levels_add_up_exactly(store_path):
    for table in ("forecasts", "forecast_history"):
        by_level = rows(store_path, f"""
            SELECT period, step,
                   SUM(CASE WHEN series_id = 'total' THEN p50 END),
                   SUM(CASE WHEN series_id IN ('Bikes', 'Clothing') THEN p50 END),
                   SUM(CASE WHEN instr(series_id, '|') > 0 THEN p50 END)
            FROM {table} GROUP BY period, step""")
        assert by_level
        for _, _, total, categories, bottom in by_level:
            assert total == categories == bottom


def test_forecasts_are_whole_units_ordered_and_not_negative(store_path):
    for p10, p50, p90 in rows(store_path, "SELECT p10, p50, p90 FROM forecasts"):
        assert 0 <= p10 <= p50 <= p90
        assert p10 == int(p10) and p50 == int(p50) and p90 == int(p90)
    assert rows(store_path, "SELECT COUNT(*) FROM forecasts") == [(7 * 3,)]


def test_short_series_are_labelled_fallback(store_path):
    found = rows(store_path, "SELECT status, model_name FROM series WHERE series_id = 'Clothing|South'")
    assert found == [("too_short", "fallback_mean3")]
    sql = "SELECT model_name FROM forecasts WHERE series_id = 'Clothing|South'"
    names = {r[0] for r in rows(store_path, sql)}
    assert names == {"fallback_mean3"}


def test_history_holds_evaluation_origins_only(store_path):
    cutoffs = [r[0] for r in rows(store_path, "SELECT DISTINCT cutoff FROM forecast_history ORDER BY 1")]
    assert cutoffs == ["2013-05", "2013-06", "2013-07", "2013-08"]


def test_one_champion_and_explanations_sum_to_p50(store_path):
    champions = rows(store_path, "SELECT DISTINCT model_name FROM backtest_metrics WHERE is_champion = 1")
    assert champions == rows(store_path, "SELECT model_name FROM runs")
    gaps = rows(store_path, """
        SELECT f.series_id, f.period, f.p50 - SUM(e.contribution_units)
        FROM forecasts f JOIN explanations e ON e.series_id = f.series_id AND e.period = f.period
        GROUP BY f.series_id, f.period""")
    assert len(gaps) == 21 and all(abs(g[2]) < 1e-6 for g in gaps)


def test_as_of_moves_the_whole_run(synth_db, tmp_path):
    pipeline.main(["--db", str(synth_db), "--out", str(tmp_path), "--models", "baselines",
                   "--no-track", "--as-of", "2013-09"])
    path = tmp_path / "forecast_store.sqlite"
    assert rows(path, "SELECT trained_through, as_of FROM runs") == [("2013-09", "2013-09")]
    assert rows(path, "SELECT MIN(period) FROM forecasts") == [("2013-10",)]


def test_a_tracked_run_registers_the_champion(synth_db, tmp_path, monkeypatch):
    """About 5 s: MLflow creates its SQLite database and logs a small pyfunc model."""
    pytest.importorskip("mlflow")
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)   # the local file, not a server
    result = pipeline.run(synth_db, tmp_path, pipeline.RunOptions(which="baselines", track=True, quiet=True))
    version = rows(tmp_path / "forecast_store.sqlite", "SELECT model_version FROM runs")[0][0]
    assert version == "1" == result["run"]["model_version"]
    assert (tmp_path / "manifest.json").is_file() and (tmp_path / "mlflow.db").is_file()

    import json

    import mlflow
    from mlflow.tracking import MlflowClient

    from forecasting.registry import REGISTERED_MODEL, connect
    connect(tmp_path)
    aliases = MlflowClient().get_registered_model(REGISTERED_MODEL).aliases
    assert {k: str(v) for k, v in aliases.items()} == {"champion": "1"}
    recipe = mlflow.pyfunc.load_model(f"models:/{REGISTERED_MODEL}@champion").predict(["recipe"])
    loaded = json.loads(recipe[0])
    assert loaded["model_name"] == result["run"]["model_name"]
    assert loaded["data_hash"] == result["run"]["data_hash"]


def test_a_tracking_uri_replaces_the_local_file(synth_db, tmp_path, monkeypatch):
    """MLFLOW_TRACKING_URI set (here a second SQLite file standing in for the MLflow App):
    the run and the registered champion land there, and no mlflow.db is written in <out>."""
    pytest.importorskip("mlflow")
    import mlflow
    from mlflow.tracking import MlflowClient

    from forecasting.registry import REGISTERED_MODEL
    remote = tmp_path / "remote"
    remote.mkdir()
    monkeypatch.chdir(remote)                  # the server's default artifact root is relative
    uri = f"sqlite:///{(remote / 'tracking.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    out = tmp_path / "out"
    try:
        result = pipeline.run(synth_db, out, pipeline.RunOptions(which="baselines", track=True, quiet=True))
        assert result["run"]["model_version"] == "1"
        assert not (out / "mlflow.db").exists() and (out / "manifest.json").is_file()
        assert out / "mlflow.db" not in result["paths"]
        assert (remote / "tracking.db").is_file()
        aliases = MlflowClient(tracking_uri=uri, registry_uri=uri).get_registered_model(
            REGISTERED_MODEL).aliases
        assert {k: str(v) for k, v in aliases.items()} == {"champion": "1"}
    finally:
        mlflow.set_tracking_uri(None)
        mlflow.set_registry_uri(None)
