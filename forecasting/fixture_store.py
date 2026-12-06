"""A tiny forecast store with literal numbers, for the tests and the golden-report eval.

``build_store(path)`` writes it with ``store.write_store``. Nothing is random and nothing is
trained: every number below is typed in, so a reader can check any test by eye.

Why it lives in the package and not in ``tests/``: the golden eval (``eval/report_eval.py``)
needs it too, and importing from ``tests/`` only works when ``tests/`` happens to be on the
path. ``tests/forecast_fixtures.py`` re-exports it, so the older tests import it unchanged.

The shape (as of ``2013-11``; the model saw actuals through ``2013-11``)::

    total
    ├── Accessories              = Accessories|Canada + Accessories|Northwest
    │   ├── Accessories|Canada     too_short: first sale 2013-02, so only 10 months
    │   └── Accessories|Northwest  0 units in 2013-01 (a month with no sale)
    └── Bikes                    = Bikes|Canada + Bikes|Northwest
        ├── Bikes|Canada
        └── Bikes|Northwest

It follows the pipeline's rules (``forecasting/panel.py``): a series runs from its first sale
to ``as_of`` with no gaps (a month with no sale is 0, not missing); ``history_months`` is the
number of months it has; a too-short bottom series is forecast by ``fallback_mean3``.

What each table is for:

* ``actuals``: 25 months (2011-11 .. 2013-11) for the bottom series, typed in below. Category
  and total actuals are the sums of their children, month by month (``sum_actuals``).
* ``series``: ``history_months``, ``first_month`` and ``last_month`` are counted from the actuals.
* ``forecasts``: 2013-12, 2014-01, 2014-02 for all seven series, p10 <= p50 <= p90. Bottom
  p50s add up to their category and categories add up to the total (a test checks this).
* ``forecast_history``: one-month-ahead (step 1) backtest rows for the two categories and the
  total in 2013-01, 2013-10 and 2013-11, plus one step-2 row the tools must ignore. The bottom
  level has no history on purpose (``forecast_vs_actual`` answers ``no_data`` there).
  Bikes 2013-10 (actual 586) is outside its interval 600..690; Accessories 2013-01 has actual 0.
* ``backtest_metrics``: three models at each level; ``lightgbm_global`` is the champion.
* ``explanations``: three drivers per forecast that add up to its p50 exactly.

Last year's actuals that the forecast tests use (category level)::

    month     Accessories  Bikes  total
    2012-12           800    525   1325
    2013-01             0    490    490
    2013-02           855    542   1397
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from forecasting import store

AS_OF = "2013-11"
RUN = {
    "run_id": "fixture-run-001", "generated_at": "2013-12-02T06:00:00+00:00", "as_of": AS_OF,
    "trained_through": AS_OF, "data_hash": "sha256:fixture0000000000", "git_commit": "fixture",
    "model_name": "lightgbm_global", "model_version": "1", "horizon": 3, "config_json": "{}",
}

# 25 months, 2011-11 .. 2013-11. Index 13 is 2012-12, 14 is 2013-01, 15 is 2013-02.
MONTHS = (["2011-11", "2011-12"] + [f"2012-{m:02d}" for m in range(1, 13)]
          + [f"2013-{m:02d}" for m in range(1, 12)])

# Bottom-level actuals, one number per month in MONTHS. None means "before the first sale".
# First line of each list: 2011-11, 2011-12, 2012-01 .. 2012-12 (14 months).
# Second line: 2013-01 .. 2013-11 (11 months).
BOTTOM_ACTUALS: dict[str, list[int | None]] = {
    "Accessories|Northwest": [695, 700, 690, 710, 720, 730, 750, 760, 770, 780, 790, 800, 810, 800,
                              0, 820, 830, 840, 850, 860, 870, 880, 890, 900, 910],
    "Bikes|Canada": [98, 100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 122, 125,
                     130, 132, 132, 134, 136, 138, 140, 142, 144, 146, 148],
    "Bikes|Northwest": [325, 330, 335, 340, 345, 350, 355, 360, 365, 370, 375, 380, 390, 400,
                        360, 410, 405, 410, 415, 420, 425, 430, 435, 440, 445],
    # too_short: first sale in 2013-02, so only the last 10 months.
    "Accessories|Canada": [None] * 15 + [35, 36, 37, 38, 39, 40, 41, 42, 43, 44],
}

# series_id, level, category, territory, status, model_name
SERIES = [
    ("total", "total", None, None, "ok", "lightgbm_global"),
    ("Accessories", "category", "Accessories", None, "ok", "lightgbm_global"),
    ("Bikes", "category", "Bikes", None, "ok", "lightgbm_global"),
    ("Accessories|Canada", "category_territory", "Accessories", "Canada", "too_short", "fallback_mean3"),
    ("Accessories|Northwest", "category_territory", "Accessories", "Northwest", "ok", "lightgbm_global"),
    ("Bikes|Canada", "category_territory", "Bikes", "Canada", "ok", "lightgbm_global"),
    ("Bikes|Northwest", "category_territory", "Bikes", "Northwest", "ok", "lightgbm_global"),
]
MODEL_OF = {row[0]: row[5] for row in SERIES}
CHILDREN = {"Accessories": ["Accessories|Canada", "Accessories|Northwest"],
            "Bikes": ["Bikes|Canada", "Bikes|Northwest"],
            "total": ["Accessories|Canada", "Accessories|Northwest", "Bikes|Canada", "Bikes|Northwest"]}

# (p10, p50, p90) for 2013-12, 2014-01, 2014-02.
FORECASTS: dict[str, list[tuple[int, int, int]]] = {
    "total": [(1340, 1510, 1690), (1270, 1432, 1600), (1345, 1514, 1695)],
    "Accessories": [(820, 940, 1070), (775, 892, 1015), (800, 924, 1055)],
    "Bikes": [(490, 570, 655), (465, 540, 620), (508, 590, 676)],
    "Accessories|Canada": [(30, 40, 52), (31, 42, 55), (33, 44, 58)],
    "Accessories|Northwest": [(780, 900, 1030), (735, 850, 975), (760, 880, 1010)],
    "Bikes|Canada": [(120, 150, 185), (112, 140, 172), (128, 160, 196)],
    "Bikes|Northwest": [(360, 420, 485), (342, 400, 462), (368, 430, 496)],
}
FORECAST_MONTHS = ["2013-12", "2014-01", "2014-02"]

# (recent_level, seasonality, trend) for each forecast month; each triple adds up to its p50.
EXPLANATIONS: dict[str, list[tuple[int, int, int]]] = {
    "total": [(1547, -64, 27), (1547, -165, 50), (1547, -105, 72)],
    "Accessories": [(954, -26, 12), (954, -84, 22), (954, -62, 32)],
    "Bikes": [(593, -38, 15), (593, -81, 28), (593, -43, 40)],
    "Accessories|Canada": [(44, -6, 2), (44, -4, 2), (44, -2, 2)],
    "Accessories|Northwest": [(910, -20, 10), (910, -80, 20), (910, -60, 30)],
    "Bikes|Canada": [(148, -3, 5), (148, -16, 8), (148, 2, 10)],
    "Bikes|Northwest": [(445, -35, 10), (445, -65, 20), (445, -45, 30)],
}
DRIVERS = ("recent_level", "seasonality", "trend")

# series_id, period, step, cutoff, p10, p50, p90, actual (the actual matches the actuals table)
HISTORY = [
    ("Accessories", "2013-01", 1, "2012-12", 700, 790, 880, 0),
    ("Accessories", "2013-10", 1, "2013-09", 870, 935, 1000, 943),
    ("Accessories", "2013-11", 1, "2013-10", 880, 940, 1010, 954),
    ("Bikes", "2013-01", 1, "2012-12", 470, 520, 570, 490),
    ("Bikes", "2013-10", 1, "2013-09", 600, 640, 690, 586),      # outside its interval
    ("Bikes", "2013-11", 1, "2013-10", 545, 600, 655, 593),
    ("Bikes", "2013-11", 2, "2013-09", 550, 610, 670, 593),      # step 2: never returned
    ("total", "2013-01", 1, "2012-12", 1200, 1310, 1420, 490),
    ("total", "2013-10", 1, "2013-09", 1480, 1575, 1670, 1529),
    ("total", "2013-11", 1, "2013-10", 1450, 1540, 1630, 1547),
]

# model_name, level, series, origins, wape, mase, bias, coverage_80, pinball, skill, is_champion
METRICS = [
    ("lightgbm_global", "total", 1, 6, 0.081, 0.7212, -0.012, 0.833, 41.0, 0.214, 1),
    ("lightgbm_global", "category", 2, 6, 0.104, 0.8123, -0.021, 0.792, 22.5, 0.187, 1),
    ("lightgbm_global", "category_territory", 3, 6, 0.146, 0.8846, -0.034, 0.778, 9.8, 0.152, 1),
    ("ets", "total", 1, 6, 0.093, 0.8015, 0.018, 0.75, 45.2, 0.097, 0),
    ("ets", "category", 2, 6, 0.119, 0.9104, 0.025, 0.75, 25.1, 0.071, 0),
    ("ets", "category_territory", 3, 6, 0.161, 0.9667, 0.031, 0.722, 10.9, 0.064, 0),
    ("seasonal_naive", "total", 1, 6, 0.103, 1.0, 0.044, 0.667, 50.3, 0.0, 0),
    ("seasonal_naive", "category", 2, 6, 0.128, 1.0, 0.052, 0.667, 27.9, 0.0, 0),
    ("seasonal_naive", "category_territory", 3, 6, 0.172, 1.0, 0.061, 0.639, 12.0, 0.0, 0),
]


def sum_actuals() -> dict[str, list[int | None]]:
    """Actuals for every series: the bottom rows as typed, parents as month-by-month sums."""
    actuals = dict(BOTTOM_ACTUALS)
    for parent, children in CHILDREN.items():
        sums: list[int | None] = []
        for i in range(len(MONTHS)):
            values = [BOTTOM_ACTUALS[c][i] for c in children if BOTTOM_ACTUALS[c][i] is not None]
            sums.append(sum(values) if values else None)
        actuals[parent] = sums
    return actuals


def direction(contribution: int) -> str:
    return "up" if contribution > 0 else "down" if contribution < 0 else "flat"


def rows() -> dict[str, list[dict[str, Any]]]:
    """Every table of the fixture store as lists of dicts, ready for ``store.write_store``."""
    months_of = {sid: [MONTHS[i] for i, v in enumerate(values) if v is not None]
                 for sid, values in sum_actuals().items()}
    actuals = [{"series_id": sid, "period": MONTHS[i], "units": float(v)}
               for sid, values in sum_actuals().items() for i, v in enumerate(values) if v is not None]
    series = [{"series_id": sid, "level": level, "category": cat, "territory": ter,
               "history_months": len(months_of[sid]), "first_month": months_of[sid][0],
               "last_month": months_of[sid][-1], "status": status, "model_name": model}
              for sid, level, cat, ter, status, model in SERIES]
    forecasts = [{"series_id": sid, "period": FORECAST_MONTHS[i], "step": i + 1, "p10": float(p10),
                  "p50": float(p50), "p90": float(p90), "model_name": MODEL_OF[sid]}
                 for sid, triples in FORECASTS.items() for i, (p10, p50, p90) in enumerate(triples)]
    explanations = [{"series_id": sid, "period": FORECAST_MONTHS[i], "driver": DRIVERS[j],
                     "contribution_units": float(c), "direction": direction(c)}
                    for sid, triples in EXPLANATIONS.items() for i, triple in enumerate(triples)
                    for j, c in enumerate(triple)]
    history = [dict(zip(["series_id", "period", "step", "cutoff", "p10", "p50", "p90", "actual"], h,
                        strict=True)) for h in HISTORY]
    metrics = [dict(zip(["model_name", "level", "series", "origins", "wape", "mase", "bias",
                         "coverage_80", "pinball", "skill_vs_baseline", "is_champion"], m, strict=True))
               for m in METRICS]
    return {"series": series, "actuals": actuals, "forecasts": forecasts, "forecast_history": history,
            "backtest_metrics": metrics, "explanations": explanations}


def build_store(path: str | Path) -> Path:
    """Write the fixture store to ``path`` and return the path."""
    return store.write_store(path, run=RUN, **rows())
