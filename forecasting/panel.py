"""Build the demand panel: monthly units per category × territory, from the warehouse.

The panel is the one table every model learns from. One row per series and month::

    series_id         category  territory   period   ds          units
    Bikes|Northwest   Bikes     Northwest   2011-01  2011-01-01  37.0

How it is made, and why:

* One SQL file (``sql/demand_monthly.sql``) reads both sales channels through the product's
  read-only query path (``run_query``: one SELECT, read-only file, ``query_only``). The
  forecaster cannot write to the warehouse. It reads the conformed view ``FactSales``
  (internet and reseller lines in one shape, ADR-0014): the same rows the chatbot's
  ``total_units`` metric sums, so "units" means one thing in chat and in the forecast.
* The two channels (internet and reseller) are summed: we forecast demand, not channel mix.
* The panel runs from ``config.FIRST_MONTH`` to the last month that BOTH channels have
  reported (a month only one channel has reported is not finished yet), or to ``as_of``.
* Each series is zero-filled from its own first sale to the last month: a month with no
  sale is 0 units, not a missing value. Before its first sale a series does not exist.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

import pandas as pd

from agentic_reporting.data.query import run_query
from forecasting import config
from forecasting.contracts import LEVELS, MIN_HISTORY, series_id
from forecasting.hierarchy import sum_panel

SQL_PATH = Path(__file__).resolve().parent / "sql" / "demand_monthly.sql"
PANEL_COLUMNS = ["series_id", "category", "territory", "period", "ds", "units"]
ROW_CAP = 1_000_000              # run_query caps rows at 200 by default; the panel needs them all
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def check_month(month: str) -> str:
    """Return ``month`` if it is a real ``YYYY-MM``; raise otherwise."""
    if not MONTH_RE.match(month or ""):
        raise ValueError(f"not a month (YYYY-MM): {month!r}")
    return month


def read_monthly(db: str | Path) -> pd.DataFrame:
    """Monthly units by period × channel × category × territory, straight from the SQL."""
    try:
        result = run_query(db, SQL_PATH.read_text(encoding="utf-8"), row_cap=ROW_CAP)
    except sqlite3.OperationalError as e:
        if "FactSales" not in str(e):
            raise
        raise RuntimeError(f"{db} has no FactSales view; add it with "
                           "python -m samples.load_adventureworks --views-only") from e
    if result.truncated:
        raise RuntimeError(f"the demand query returned more than {ROW_CAP} rows")
    raw = pd.DataFrame(result.rows, columns=result.columns)
    raw["units"] = raw["units"].astype(float)
    return raw


def last_common_month(raw: pd.DataFrame) -> str:
    """The last month present in EVERY channel: later months are not complete yet."""
    return str(raw.groupby("channel")["period"].max().min())


def choose_last_month(raw: pd.DataFrame, as_of: str | None) -> str:
    """The panel's last month: the last common month, or ``as_of`` if that is earlier."""
    common = last_common_month(raw)
    if as_of is None:
        return common
    if check_month(as_of) > common:
        raise ValueError(f"as_of {as_of} is later than the data ({common} is the last full month)")
    return as_of


def _zero_fill(rows: pd.DataFrame, last_month: str) -> pd.DataFrame:
    """One series' months from its first sale to ``last_month``; months with no sale get 0."""
    months = pd.date_range(f"{rows['period'].min()}-01", f"{last_month}-01", freq=config.FREQ)
    periods = months.strftime("%Y-%m")
    units = rows.set_index("period")["units"].reindex(periods, fill_value=0.0)
    return pd.DataFrame({"period": periods, "ds": months, "units": units.to_numpy(dtype=float)})


def build_panel(raw: pd.DataFrame, last_month: str,
                first_month: str = config.FIRST_MONTH) -> pd.DataFrame:
    """The bottom-level panel (see the module docstring), sorted by series and month."""
    inside = raw[(raw["period"] >= first_month) & (raw["period"] <= last_month)]
    units = inside.groupby(["category", "territory", "period"], as_index=False)["units"].sum()
    parts = []
    for (category, territory), rows in units.groupby(["category", "territory"]):
        part = _zero_fill(rows, last_month)
        part.insert(0, "territory", territory)
        part.insert(0, "category", category)
        part.insert(0, "series_id", series_id(category, territory))
        parts.append(part)
    if not parts:
        raise ValueError(f"no sales between {first_month} and {last_month}")
    panel = pd.concat(parts, ignore_index=True)
    return panel[PANEL_COLUMNS].sort_values(["series_id", "ds"], ignore_index=True)


def data_hash(panel: pd.DataFrame) -> str:
    """sha256 of the bottom panel as sorted text lines ``series_id,period,units``."""
    rows = panel.sort_values(["series_id", "period"])
    text = "\n".join(f"{s},{p},{u:.4f}" for s, p, u in
                     zip(rows["series_id"], rows["period"], rows["units"], strict=True))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def series_catalog(panel: pd.DataFrame) -> pd.DataFrame:
    """Every series at every level: history length, first and last month, and status."""
    parts = []
    for level in LEVELS:
        frame = sum_panel(panel, level)
        info = frame.groupby("series_id", as_index=False).agg(
            category=("category", "first"), territory=("territory", "first"),
            history_months=("period", "size"), first_month=("period", "min"),
            last_month=("period", "max"))
        info.insert(1, "level", level)
        parts.append(info)
    catalog = pd.concat(parts, ignore_index=True)
    catalog["status"] = ["ok" if n >= MIN_HISTORY else "too_short" for n in catalog["history_months"]]
    return catalog


def load_panel(db: str | Path, as_of: str | None = None) -> tuple[pd.DataFrame, str]:
    """Read the warehouse and build the panel. Returns ``(panel, last_month)``."""
    raw = read_monthly(db)
    last_month = choose_last_month(raw, as_of)
    return build_panel(raw, last_month), last_month
