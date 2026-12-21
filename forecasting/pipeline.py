"""The forecasting pipeline: warehouse → panel → backtest → gate → forecast → store.

    python -m forecasting.pipeline --db samples/adventureworks.sqlite --out forecasting/out \\
        [--as-of YYYY-MM] [--models baselines|all] [--no-track]

Each step is one function, called in this order by ``run``:

    build panel → checks → backtest → metrics → gate → production forecast
    → explanations → write store → track and register → model card

The pipeline stops with a clear error if a data check fails. It never stops because the
gate kept a baseline: that is a normal, valid outcome.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from forecasting import checks, config, explain, models, production, store
from forecasting.backtest import run_backtest
from forecasting.contracts import HORIZON, LEVELS
from forecasting.gate import GateDecision, decide
from forecasting.hierarchy import sum_panel
from forecasting.intervals import split_origins
from forecasting.model_card import write_model_card
from forecasting.panel import data_hash, load_panel, series_catalog
from forecasting.scoring import metrics_table


@dataclass(frozen=True)
class RunOptions:
    """How to run: the month cap, which models, MLflow on or off, and the printed summary."""

    as_of: str | None = None
    which: str = "all"
    track: bool = True
    quiet: bool = False


@dataclass(frozen=True)
class Outputs:
    """What the steps computed: what the store, the registry and the model card are built from."""

    panel: pd.DataFrame
    catalog: pd.DataFrame
    table: pd.DataFrame
    decision: GateDecision
    forecasts: pd.DataFrame
    history: pd.DataFrame
    explanations: pd.DataFrame


def git_commit() -> str:
    """The code's commit: from git when there is a checkout, else ``GIT_COMMIT`` (the cloud
    image has no git; the commit is baked in at build time, ADR-0023), else ``unknown``."""
    fallback = os.environ.get("GIT_COMMIT") or "unknown"
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=10, cwd=Path(__file__).resolve().parent)
    except (OSError, subprocess.SubprocessError):
        return fallback
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else fallback


def step_panel(db: Path, as_of: str | None) -> tuple[pd.DataFrame, str]:
    return load_panel(db, as_of)


def step_checks(panel: pd.DataFrame, db: Path, last_month: str) -> list[checks.CheckResult]:
    results = checks.run_checks(panel, db, config.FIRST_MONTH, last_month)
    checks.stop_on_failure(results)
    return results


def step_backtest(panel: pd.DataFrame, chosen: dict[str, models.ModelFn]) -> pd.DataFrame:
    return run_backtest(panel, chosen, HORIZON)


def step_metrics(backtest: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    return metrics_table(backtest, panel, models.BASELINES)


def step_gate(table: pd.DataFrame) -> GateDecision:
    return decide(table, models.BASELINES)


def step_forecast(panel: pd.DataFrame, catalog: pd.DataFrame, backtest: pd.DataFrame,
                  champion: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(forecasts rows, forecast_history rows) for the champion, at every level."""
    champ = backtest[backtest["model_name"] == champion]
    calibration, evaluation = split_origins(sorted(champ["cutoff"].unique()))
    bottom = production.refit_bottom(panel, catalog, models.MODELS[champion], champion)
    every_origin = calibration + evaluation       # production intervals use all origins
    forecasts = production.production_forecast(
        bottom, production.level_quantiles(champ, every_origin), champion)
    history = production.forecast_history(
        champ, production.level_quantiles(champ, calibration), evaluation)
    return forecasts, history


def all_actuals(panel: pd.DataFrame) -> pd.DataFrame:
    """``series_id, period, units`` at every level."""
    return pd.concat([sum_panel(panel, level)[["series_id", "period", "units"]] for level in LEVELS],
                     ignore_index=True)


def step_explain(forecasts: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    return explain.explain(forecasts, all_actuals(panel))


def records(frame: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    """Rows as dicts with plain Python values (NaN → None) for the store."""
    clean = frame[columns].astype(object).where(frame[columns].notna(), None)
    return clean.to_dict("records")


def series_rows(catalog: pd.DataFrame, champion: str) -> list[dict[str, Any]]:
    """The ``series`` table: who forecasts each series (too-short bottom series: the fallback)."""
    short_bottom = (catalog["level"] == "category_territory") & (catalog["status"] == "too_short")
    frame = catalog.assign(model_name=champion)
    frame.loc[short_bottom, "model_name"] = production.FALLBACK_NAME
    return records(frame, ["series_id", "level", "category", "territory", "history_months",
                           "first_month", "last_month", "status", "model_name"])


def run_row(panel: pd.DataFrame, as_of: str | None, champion: str, version: str,
            chosen: list[str]) -> dict[str, Any]:
    trained = production.trained_through(panel)
    return {
        "run_id": uuid.uuid4().hex,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "as_of": as_of or trained, "trained_through": trained, "data_hash": data_hash(panel),
        "git_commit": git_commit(), "model_name": champion, "model_version": version,
        "horizon": HORIZON, "config_json": json.dumps({**config.as_dict(), "models": chosen}),
    }


def step_write_store(out: Path, run: dict[str, Any], outputs: Outputs) -> Path:
    table = outputs.table
    metrics = table.assign(is_champion=(table["model_name"] == run["model_name"]).astype(int))
    return store.write_store(
        out / "forecast_store.sqlite", run=run,
        series=series_rows(outputs.catalog, run["model_name"]),
        actuals=records(all_actuals(outputs.panel), ["series_id", "period", "units"]),
        forecasts=records(outputs.forecasts,
                          ["series_id", "period", "step", "p10", "p50", "p90", "model_name"]),
        forecast_history=records(outputs.history, ["series_id", "period", "step", "cutoff", "p10",
                                                   "p50", "p90", "actual"]),
        backtest_metrics=records(metrics, list(metrics.columns)),
        explanations=records(outputs.explanations, ["series_id", "period", "driver",
                                                    "contribution_units", "direction"]),
        drift=[])


def step_track(out: Path, outputs: Outputs, chosen: list[str], as_of: str | None) -> str:
    """Log to MLflow and register the recipes. Returns the champion's registry version."""
    from forecasting import registry  # imported here: MLflow loads only when tracking is on

    panel, table, decision = outputs.panel, outputs.table, outputs.decision
    manifest = {
        "data_hash": data_hash(panel), "git_commit": git_commit(), "as_of": as_of,
        "training_window": [config.FIRST_MONTH, production.trained_through(panel)],
        "trained_through": production.trained_through(panel), "models": chosen,
        "gate": asdict(decision), "metrics": records(table, list(table.columns)),
        "config": config.as_dict(),
    }
    params = {**config.as_dict(), "data_hash": manifest["data_hash"], "as_of": as_of,
              "git_commit": manifest["git_commit"], "models": ",".join(chosen)}
    return registry.track(out, params, table, manifest, decision)


def print_summary(table: pd.DataFrame, decision: GateDecision, paths: list[Path]) -> None:
    shown = ["model_name", "series", "origins", "wape", "mase", "bias", "coverage_80", "pinball",
             "skill_vs_baseline"]
    for level in LEVELS:
        print(f"\n== backtest metrics, level {level} ==")
        part = table[table["level"] == level].sort_values("wape")
        print(part[shown].to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print(f"\n== gate: champion {decision.champion} (promoted: {decision.promoted}) ==")
    for reason in decision.reasons:
        print(f"- {reason}")
    for warning in decision.warnings:
        print(f"WARNING: {warning}")
    print("\n== written ==")
    for path in paths:
        print(f"  {path}")


def run(db: Path, out: Path, options: RunOptions = RunOptions()) -> dict[str, Any]:
    """Run every step in order. Returns the run row, the gate decision and the paths."""
    chosen = models.select(options.which)
    panel, last_month = step_panel(db, options.as_of)
    step_checks(panel, db, last_month)
    catalog = series_catalog(panel)
    backtest = step_backtest(panel, chosen)
    table = step_metrics(backtest, panel)
    decision = step_gate(table)
    forecasts, history = step_forecast(panel, catalog, backtest, decision.champion)
    explanations = step_explain(forecasts, panel)
    outputs = Outputs(panel=panel, catalog=catalog, table=table, decision=decision,
                      forecasts=forecasts, history=history, explanations=explanations)
    out.mkdir(parents=True, exist_ok=True)
    # Tracking runs before the store is written: the store records the registry version.
    track = options.track
    version = step_track(out, outputs, list(chosen), options.as_of) if track else "untracked"
    run_info = run_row(panel, options.as_of, decision.champion, version, list(chosen))
    store_path = step_write_store(out, run_info, outputs)
    card = write_model_card(out / "model_card.md", run_info, catalog, table, decision)
    paths = [store_path, card] + [p for p in (out / "mlflow.db", out / "manifest.json")
                                  if track and p.is_file()]   # no mlflow.db with a remote server
    if not options.quiet:
        print_summary(table, decision, paths)
    return {"run": run_info, "decision": decision, "table": table, "catalog": catalog,
            "backtest": backtest, "paths": paths}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m forecasting.pipeline", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, required=True, help="the warehouse SQLite file")
    parser.add_argument("--out", type=Path, default=Path("forecasting/out"))
    parser.add_argument("--as-of", default=None, help="last month to use, YYYY-MM (a cap)")
    parser.add_argument("--models", choices=["baselines", "all"], default="all")
    parser.add_argument("--no-track", action="store_true", help="skip MLflow entirely")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    run(args.db, args.out, RunOptions(as_of=args.as_of, which=args.models, track=not args.no_track))
    print(f"\ndone in {time.perf_counter() - started:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
