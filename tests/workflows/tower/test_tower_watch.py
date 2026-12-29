"""The watcher on the sample data: it must find what a person can check by hand in the forecast store."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentic_reporting.workflows.tower.sighting import DataGap, RangeMiss, title_of
from agentic_reporting.workflows.tower.watch import MOST_CASES, changed_months, closed_month, sightings
from forecasting.store import open_ro

GOLDEN = json.loads((Path(__file__).resolve().parents[3] / "eval" / "datasets" / "golden"
                     / "tower_cases.json").read_text(encoding="utf-8"))["months"]


@pytest.fixture(scope="module")
def store(forecast_store: Path) -> Iterator[sqlite3.Connection]:
    connection = open_ro(forecast_store)
    yield connection
    connection.close()


@pytest.mark.parametrize("month", GOLDEN)
def test_a_month_gives_the_golden_cases_and_the_biggest_miss_first(month: str, store: sqlite3.Connection,
                                                                   sales: Path) -> None:
    golden = GOLDEN[month]
    expected = [DataGap(source=source, month=month, last_day=day) for source, day in golden["gaps"]]
    expected += [RangeMiss(series=series, month=month, forecast=forecast, actual=actual)
                 for series, forecast, _, _, actual in golden["misses"]]
    seen = sightings(month, store, sales)
    assert seen == expected[:MOST_CASES]
    assert len(seen) == golden["opens"]


@pytest.mark.parametrize("month", GOLDEN)
def test_the_golden_file_holds_every_miss_of_the_store(month: str, store: sqlite3.Connection) -> None:
    rows = store.execute("SELECT series_id, p50, p10, p90, actual, status FROM forecast_history "
                         "JOIN series USING (series_id) WHERE step = 1 AND period = ? "
                         "AND NOT actual BETWEEN p10 AND p90", (month,)).fetchall()
    golden = GOLDEN[month]
    assert sorted(list(row[:5]) for row in rows if row[5] == "ok") == sorted(golden["misses"])
    assert [row[0] for row in rows if row[5] != "ok"] == golden["too_short"]


@pytest.mark.parametrize("month", ["2013-08", "2013-09", "2013-10"])
def test_a_source_that_books_only_on_the_last_days_is_no_gap(month: str, store: sqlite3.Connection,
                                                              sales: Path) -> None:
    last = sqlite3.connect(sales).execute(
        "SELECT MAX(OrderDate) FROM FactSales WHERE Channel = 'Reseller' AND OrderDate LIKE ?",
        (f"{month}%",)).fetchone()[0]
    assert last[:10] == f"{month}-29"                          # the trap: the month's own orders stop early
    assert not [seen for seen in sightings(month, store, sales) if seen.kind == "data_gap"]


def test_the_months_worth_a_replay_come_from_the_store(store: sqlite3.Connection) -> None:
    assert changed_months(store) == ["2013-06", "2013-07", "2013-09"]


def test_a_live_run_looks_at_the_newest_month_with_sales(store: sqlite3.Connection) -> None:
    assert closed_month(store) == "2013-11"


def test_the_headline_case_is_sixteen_percent_under_forecast(store: sqlite3.Connection, sales: Path) -> None:
    assert title_of(sightings("2013-06", store, sales)[0]) == \
        "All products together sold 16% under forecast in June 2013"
