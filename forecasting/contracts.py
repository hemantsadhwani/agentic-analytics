"""The forecast contract: levels, series ids, statuses and the table every tool returns.

Everything the pipeline writes and the MCP server returns is named here, once. The pipeline,
the store, the server, the report graph and the tests all import from this file, so a column
cannot be renamed in one place and forgotten in another.

**Grain.** Monthly units (``OrderQuantity``), internet and reseller channels summed, at three
levels of one hierarchy::

    total  →  category (4)  →  category_territory (category × sales territory region, 40)

Forecasts are made at the bottom level and summed upward, so the levels always add up.

**A tool never returns a bare number.** It returns a ``ToolResult``: a status, a table
(``columns`` + ``rows``) and ``meta`` (which run, which model, which data). A refusal is a
status with no rows, never a guess.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

HORIZON = 3                     # months ahead; the server refuses anything longer
MIN_HISTORY = 24                # months of history a series needs before a model may forecast it
UNIT = "units"
SEP = "|"                       # series id of the bottom level: "<category>|<territory>"

# The band the tools return: p10 and p90 make an 80% interval. Part of the contract (the
# column names p10 and p90 say it), so a reader of the store may name the level. The pipeline
# reads the same two numbers through ``forecasting.config``.
LOWER_Q = 0.10
UPPER_Q = 0.90

Level = Literal["total", "category", "category_territory"]
LEVELS: tuple[str, ...] = ("total", "category", "category_territory")

# ok              rows are returned
# unknown_series  no such category / territory / series id
# too_short       the series has under MIN_HISTORY months; only a flagged fallback exists
# stale           the caller asked for forecasts as of a later month than the store holds
# out_of_horizon  more than HORIZON months ahead, or a period the store does not cover
# no_data         the store has nothing for this request (for example an empty date range)
Status = Literal["ok", "unknown_series", "too_short", "stale", "out_of_horizon", "no_data"]
SeriesStatus = Literal["ok", "too_short"]

TOOLS: tuple[str, ...] = ("list_series", "get_forecast", "forecast_vs_actual",
                          "explain_forecast", "backtest_report")

# The columns of each tool's table, in order. Percentages are plain numbers (12.5 means 12.5%).
COLUMNS: dict[str, list[str]] = {
    "list_series": ["series_id", "level", "category", "territory", "history_months", "status"],
    "get_forecast": ["series_id", "category", "territory", "period", "p10", "p50", "p90",
                     "same_period_last_year", "change_vs_last_year_pct"],
    "forecast_vs_actual": ["series_id", "period", "forecast_p50", "actual", "error",
                           "abs_pct_error", "inside_interval"],
    "explain_forecast": ["driver", "contribution_units", "direction"],
    "backtest_report": ["model_name", "level", "series", "origins", "wape_pct", "mase",
                        "bias_pct", "coverage_80_pct", "skill_vs_baseline_pct", "is_champion"],
}


def series_id(category: str | None = None, territory: str | None = None) -> str:
    """``total``, ``Bikes`` or ``Bikes|Northwest``. A territory needs a category."""
    if territory and not category:
        raise ValueError("a territory needs a category (the hierarchy is total → category → territory)")
    if not category:
        return "total"
    return f"{category}{SEP}{territory}" if territory else category


def level_of(sid: str) -> str:
    if sid == "total":
        return "total"
    return "category_territory" if SEP in sid else "category"


class Meta(BaseModel):
    """Where a table came from. Copied from the store's one ``runs`` row."""
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    run_id: str
    model_name: str
    model_version: str
    trained_through: str            # last month of actuals the model saw, YYYY-MM
    as_of: str                      # the data release month, YYYY-MM
    data_hash: str                  # sha256 of the training panel
    generated_at: str               # ISO time the store was written
    unit: str = UNIT
    source: str = "forecast_store"  # forecast_vs_actual says "backtest" until live forecasts exist
    note: str | None = None         # for example which series were left out and why


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    meta: Meta


# ------------------------------------------------------------------ tool inputs
class ListSeriesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Level | None = None


class GetForecastIn(BaseModel):
    """``level`` picks the grain. ``category`` / ``territory`` narrow it; left out, every series
    of that level is returned. ``as_of`` is the month the caller expects the forecasts to be
    based on: an older store answers ``stale``."""
    model_config = ConfigDict(extra="forbid")
    level: Level = "category"
    category: str | None = None
    territory: str | None = None
    horizon_months: int = Field(default=HORIZON, ge=1)   # over HORIZON → out_of_horizon, not an error
    as_of: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


class ForecastVsActualIn(BaseModel):
    """One-month-ahead forecasts against what happened, for past months ``from_period`` to
    ``to_period`` (both inclusive, YYYY-MM)."""
    model_config = ConfigDict(extra="forbid")
    level: Level = "category"
    category: str | None = None
    territory: str | None = None
    from_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    to_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


class ExplainForecastIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    series_id: str
    period: str = Field(pattern=r"^\d{4}-\d{2}$")


class BacktestReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    model_name: str | None = None
    level: Level | None = None
