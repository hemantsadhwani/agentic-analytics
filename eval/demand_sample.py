"""A forecast store and its full backtest, made once per process, for the tests and ``--fake`` evals.

    s = sample(Path("samples/adventureworks.sqlite"))
    s.store          # forecast_store.sqlite, written by the real pipeline (no MLflow)
    s.backtest       # the pipeline's own backtest frame: every model, origin, series and step
    s.retest         # a WorkerDeps.retest that hands back one model's rows from that frame

Why: a real re-test of all eight models takes about 25 s, and the pipeline about 30 s. The
worker re-tests with exactly the pipeline's backtest (``forecasting.backtest.run_backtest``,
one model at a time), so the pipeline's frame IS what the worker would compute. Reusing it
keeps the test suite and the offline eval fast while every other step runs for real.

Laptop and CI only (it refuses to run in AWS Lambda). It is in no image: ``eval/`` is never packed.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from demand_agent.config import refuse_in_lambda


@dataclass(frozen=True)
class Sample:
    store: Path
    backtest: Any                       # pandas DataFrame
    seconds: float

    def retest(self, panel: Any, name: str, fn: Any) -> Any:
        rows = self.backtest[self.backtest["model_name"] == name]
        if rows.empty:
            raise KeyError(f"the sample backtest has no model {name}")
        return rows.copy()


@lru_cache(maxsize=4)
def sample(db: Path, which: str = "all") -> Sample:
    """Run the pipeline once on ``db`` (cached for the life of the process)."""
    refuse_in_lambda("eval.demand_sample")
    import time

    from forecasting.pipeline import RunOptions, run

    out = Path(tempfile.mkdtemp(prefix="demand-sample-"))
    atexit.register(shutil.rmtree, out, True)
    t0 = time.perf_counter()
    res = run(Path(db), out, RunOptions(which=which, track=False, quiet=True))
    return Sample(store=out / "forecast_store.sqlite", backtest=res["backtest"],
                  seconds=round(time.perf_counter() - t0, 1))
