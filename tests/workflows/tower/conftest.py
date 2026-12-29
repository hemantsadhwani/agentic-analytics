"""The sample sales data, and the forecast store the real pipeline makes from it (about 30 s, once)."""

from __future__ import annotations

from pathlib import Path

import pytest

SALES = Path(__file__).resolve().parents[3] / "samples" / "adventureworks.sqlite"


@pytest.fixture(scope="session")
def sales() -> Path:
    if not SALES.exists():
        pytest.skip("samples/adventureworks.sqlite is not here: run python -m samples.load_adventureworks")
    return SALES


@pytest.fixture(scope="session")
def forecast_store(sales: Path) -> Path:
    from eval.demand_sample import sample
    return sample(sales).store
