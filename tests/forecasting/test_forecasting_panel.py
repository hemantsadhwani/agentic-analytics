"""Building the panel from a synthetic warehouse, and the data checks."""

from __future__ import annotations

import forecasting_synth
import pytest

from agentic_reporting.data.spec import validate_sql
from forecasting import checks
from forecasting.panel import SQL_PATH, build_panel, data_hash, load_panel, read_monthly, series_catalog


@pytest.fixture(scope="module")
def synth_db(tmp_path_factory):
    return forecasting_synth.build(tmp_path_factory.mktemp("fc") / "synth.sqlite")


@pytest.fixture(scope="module")
def unmapped_db(tmp_path_factory):
    return forecasting_synth.build(tmp_path_factory.mktemp("fc") / "unmapped.sqlite",
                                   unmapped_sale=True)


def test_the_sql_passes_the_product_sql_guard():
    validate_sql(SQL_PATH.read_text(encoding="utf-8"))


def test_panel_window_starts_2011_and_ends_on_the_last_month_of_both_channels(synth_db):
    panel, last = load_panel(synth_db)
    assert last == "2013-11"                      # internet has 2013-12, reseller does not
    assert panel["period"].min() == "2011-01"     # the three-day December 2010 is dropped
    assert panel["period"].max() == "2013-11"
    assert sorted(panel["series_id"].unique()) == ["Bikes|North", "Bikes|South",
                                                   "Clothing|North", "Clothing|South"]


def test_a_month_without_sales_is_zero_not_missing(synth_db):
    panel, _ = load_panel(synth_db)
    row = panel[(panel["series_id"] == "Bikes|South") & (panel["period"] == "2012-03")]
    assert row["units"].tolist() == [0.0]


def test_a_series_starts_at_its_own_first_sale(synth_db):
    panel, _ = load_panel(synth_db)
    late = panel[panel["series_id"] == "Clothing|South"]
    assert late["period"].min() == "2012-12" and len(late) == 12


def test_as_of_caps_the_panel_and_a_future_as_of_is_refused(synth_db):
    panel, last = load_panel(synth_db, as_of="2013-06")
    assert last == "2013-06" and panel["period"].max() == "2013-06"
    with pytest.raises(ValueError, match="later than the data"):
        load_panel(synth_db, as_of="2014-01")
    with pytest.raises(ValueError, match="not a month"):
        load_panel(synth_db, as_of="2013-13")


def test_catalog_has_three_levels_and_flags_short_series(synth_db):
    panel, _ = load_panel(synth_db)
    catalog = series_catalog(panel).set_index("series_id")
    assert catalog.loc["total", "level"] == "total" and catalog.loc["total", "history_months"] == 35
    assert catalog.loc["Clothing", "status"] == "ok"
    assert catalog.loc["Clothing|South", "status"] == "too_short"
    assert catalog.loc["Bikes|North", "status"] == "ok"
    assert len(catalog) == 1 + 2 + 4


def test_data_hash_is_stable_and_sees_a_one_unit_change(synth_db):
    panel, _ = load_panel(synth_db)
    assert data_hash(panel) == data_hash(panel.sample(frac=1, random_state=0))
    changed = panel.copy()
    changed.loc[0, "units"] += 1
    assert data_hash(changed) != data_hash(panel)


def test_every_check_passes_on_good_data(synth_db):
    panel, last = load_panel(synth_db)
    results = checks.run_checks(panel, synth_db, "2011-01", last)
    assert all(r.ok for r in results), results
    checks.stop_on_failure(results)


def test_total_check_catches_a_panel_that_lost_units(synth_db):
    panel, last = load_panel(synth_db)
    broken = panel.iloc[1:]
    result = checks.total_matches_warehouse(broken, synth_db, "2011-01", last)
    assert not result.ok


def test_unmapped_sales_are_found_and_stop_the_pipeline(unmapped_db):
    panel, last = load_panel(unmapped_db)
    results = {r.name: r for r in checks.run_checks(panel, unmapped_db, "2011-01", last)}
    assert not results["every_sale_mapped"].ok and "7 units" in results["every_sale_mapped"].detail
    assert not results["total_matches_warehouse"].ok
    with pytest.raises(RuntimeError, match="data checks failed"):
        checks.stop_on_failure(list(results.values()))


def test_negative_units_and_gaps_fail_their_checks(synth_db):
    raw = read_monthly(synth_db)
    panel = build_panel(raw, "2013-11")
    negative = panel.assign(units=panel["units"].where(panel.index != 3, -1.0))
    assert not checks.no_negative_units(negative).ok
    gap = panel.drop(index=5)
    assert not checks.no_missing_months(gap).ok
    assert not checks.last_month_is(panel, "2013-12").ok
    assert not checks.expected_columns(panel.drop(columns=["units"])).ok
