"""Experiment tracking and the model registry, with MLflow.

* **Where.** On a laptop: ``<out>/mlflow.db`` (SQLite), artifacts under ``<out>/mlartifacts``.
  When ``MLFLOW_TRACKING_URI`` is set (in the cloud: the ARN of a SageMaker MLflow App,
  ADR-0023), runs and registered models go there instead, and the artifacts go to that
  server's own artifact store. The ``sagemaker-mlflow`` plugin turns an ARN into a signed
  HTTPS client; no file is kept locally.
* **Tracking.** One MLflow run per pipeline run. Logged: parameters (config, data hash, git
  commit), metrics per model and level, the metrics CSV and a ``manifest.json``.
* **Registry.** The registered model ``demand-forecast`` holds a tiny pyfunc model that
  carries a **recipe**: the model name plus the config and data hash. These models are refit
  from scratch on every run, so "the model" is code + config + data, not a saved weights file.
  The alias ``champion`` points at the gate's winner, ``challenger`` at the best non-baseline.

This module imports MLflow at the top, so the pipeline imports it only when tracking is on.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import mlflow
import pandas as pd
from mlflow.tracking import MlflowClient

from forecasting.gate import GateDecision

EXPERIMENT = "demand-forecast"
REGISTERED_MODEL = "demand-forecast"
TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"   # MLflow's own name for it


class Recipe(mlflow.pyfunc.PythonModel):
    """MLflow's registry stores pyfunc models, and a pyfunc model must be a ``PythonModel``
    subclass. It holds the recipe; ``predict`` returns it as one JSON string per input."""

    def __init__(self, recipe: dict[str, Any]) -> None:
        self.recipe = recipe

    def predict(self, model_input: list[str]) -> list[str]:   # typed: MLflow infers the signature
        return [json.dumps(self.recipe, sort_keys=True) for _ in model_input]


def remote_uri() -> str | None:
    """The tracking server from ``MLFLOW_TRACKING_URI``, or None for the local SQLite file."""
    return os.environ.get(TRACKING_URI_ENV, "").strip() or None


def connect(out: Path) -> str:
    """Point MLflow at the remote server if one is set, else at ``<out>/mlflow.db``; create
    the experiment once. Returns its id."""
    uri = remote_uri()
    if uri:
        mlflow.set_tracking_uri(uri)
        mlflow.set_registry_uri(uri)
        found = mlflow.get_experiment_by_name(EXPERIMENT)
        # no artifact_location: the server puts artifacts in its own store (an S3 prefix)
        return found.experiment_id if found else mlflow.create_experiment(EXPERIMENT)
    out = out.resolve()
    mlflow.set_tracking_uri(f"sqlite:///{(out / 'mlflow.db').as_posix()}")
    mlflow.set_registry_uri(f"sqlite:///{(out / 'mlflow.db').as_posix()}")
    found = mlflow.get_experiment_by_name(EXPERIMENT)
    if found:
        return found.experiment_id
    return mlflow.create_experiment(EXPERIMENT, artifact_location=(out / "mlartifacts").as_uri())


def flat_metrics(table: pd.DataFrame) -> dict[str, float]:
    """``{"lgbm_global.category.wape": 0.21, ...}``; missing values are left out."""
    out = {}
    for _, row in table.iterrows():
        for col in ("wape", "mase", "bias", "coverage_80", "pinball", "skill_vs_baseline"):
            if pd.notna(row[col]):
                out[f"{row['model_name']}.{row['level']}.{col}"] = float(row[col])
    return out


def register(name: str, recipe: dict[str, Any]) -> str:
    """Log one recipe model in the active run and register it. Returns the version."""
    info = mlflow.pyfunc.log_model(
        name=f"recipe_{name}", python_model=Recipe(recipe),
        registered_model_name=REGISTERED_MODEL,
        pip_requirements=[f"mlflow=={mlflow.__version__}", "pandas"])   # skip slow inference
    return str(info.registered_model_version)


def track(out: Path, params: dict[str, Any], table: pd.DataFrame, manifest: dict[str, Any],
          decision: GateDecision) -> str:
    """Log the run, register the recipes, set the aliases. Returns the champion's version."""
    champion, challenger = decision.champion, decision.challenger
    experiment_id = connect(out)
    manifest_path = out / "manifest.json"
    results_path = out / "backtest_metrics.csv"
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    table.to_csv(results_path, index=False)
    with mlflow.start_run(experiment_id=experiment_id, run_name=f"forecast-{manifest['trained_through']}"):
        mlflow.log_params({k: str(v)[:500] for k, v in params.items()})   # MLflow's value limit
        mlflow.log_metrics(flat_metrics(table))
        mlflow.log_artifact(str(manifest_path))
        mlflow.log_artifact(str(results_path))
        base = {"config": manifest["config"], "data_hash": manifest["data_hash"],
                "git_commit": manifest["git_commit"]}
        versions = {champion: register(champion, {**base, "model_name": champion})}
        if challenger and challenger not in versions:
            versions[challenger] = register(challenger, {**base, "model_name": challenger})
    client = MlflowClient()
    client.set_registered_model_alias(REGISTERED_MODEL, "champion", versions[champion])
    if challenger:
        client.set_registered_model_alias(REGISTERED_MODEL, "challenger", versions[challenger])
    return versions[champion]
