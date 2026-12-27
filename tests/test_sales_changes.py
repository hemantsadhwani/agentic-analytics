"""The sales pipeline over several days: corrections, returns, decisions, roll backs (review, 27 Dec 2026)."""

from __future__ import annotations

from decimal import Decimal

import pytest
import sales_helpers as company

from sales_pipeline import raw, steps
from sales_pipeline.parquet import table_key, write_rows
from sales_pipeline.publish import CannotRollBack, roll_back
from sales_pipeline.run import ended_well, run


@pytest.fixture
def pipeline(tmp_path):
    settings = company.settings(tmp_path)
    run(settings, company.state_of(1))
    return settings


def orders(pipeline) -> dict[str, Decimal]:
    return {r["order_number"]: r["sales_amount"] for r in company.rows(pipeline.store, "gold", "fact_sales")}


def good_sales(count: int, start: int = 9000) -> list[str]:
    return [company.sale(start + n, day=30 + n % 10) for n in range(count)]


def until_publish(pipeline, number: int) -> dict:
    state = steps.plan(pipeline, steps.land(pipeline, company.state_of(number)))
    for name in ("silver", "gold", "balance"):
        state = steps.STEPS[name](pipeline, state)
    return state


# --- a person is called --------------------------------------------------------------------------

def test_new_rows_in_quarantine_are_published_around_and_a_person_is_called_once(pipeline):
    bad = company.sale(8000, day=30, ProductKey=9)
    company.send(pipeline.store, "FactInternetSales", [*good_sales(20), bad], folder="b")
    end = run(pipeline, company.state_of(2))
    assert end["status"] == "needs_a_person" and not ended_well(end)
    assert company.record(pipeline, 2)["status"] == "published" and "SO9000" in orders(pipeline)
    assert "1 more row" in company.record(pipeline, 2)["message"]
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"


def test_a_product_missing_from_a_new_file_cannot_take_live_sales_away(tmp_path):
    files = company.company()
    files["FactInternetSales"][10] = company.sale(1010, day=5, ProductKey=2)
    pipeline = company.settings(tmp_path, files)
    first = run(pipeline, company.state_of(1))
    company.send(pipeline.store, "DimProduct", [company.product(1, "Red Helmet")], folder="b")
    end = run(pipeline, company.state_of(2))
    assert end["status"] == "refused" and "1 live row" in end["message"]
    assert "unknown_code" in company.record(pipeline, 2)["message"]         # and why it is missing
    assert company.live_version(pipeline.store) == first["version"] and "SO1010" in orders(pipeline)


def test_the_rows_of_a_withdrawn_file_leave_without_a_question(pipeline):
    company.send(pipeline.store, "FactInternetSales", good_sales(1), folder="b")
    run(pipeline, company.state_of(2))
    raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "withdrawn", reason="wrong file")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed" and "SO9000" not in orders(pipeline)


def test_a_refused_file_calls_a_person_even_before_the_first_load(tmp_path):
    files = company.company()
    del files["FactResellerSales"]
    pipeline = company.settings(tmp_path, files)
    pipeline.store.put(f"incoming/{company.TESTER}/a/FactResellerSales.csv", "caf\u00e9".encode("latin-1"))
    end = run(pipeline, company.state_of(1))
    assert end["status"] == "needs_a_person" and end["missing"] == ["FactResellerSales"]
    assert run(pipeline, company.state_of(2))["status"] == "waiting"


# --- corrections ---------------------------------------------------------------------------------

def test_a_correction_waits_for_a_person_then_replaces_the_old_row(pipeline):
    company.send(pipeline.store, "FactInternetSales",
                 [company.sale(1000, SalesAmount="90.0000"), *good_sales(20)], folder="b")
    assert run(pipeline, company.state_of(2))["status"] == "needs_a_person"
    assert orders(pipeline)["SO1000"] == Decimal("100.0000")
    correction = company.newest_file_id(pipeline.store)
    raw.decide(pipeline.store, correction, "accepted", reason="the shop gave a discount")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"
    assert orders(pipeline)["SO1000"] == Decimal("90.0000") and len(orders(pipeline)) == 60 + 30 + 20
    waiting = company.rows(pipeline.store, "silver", "sales_quarantine")
    assert [(r["reason"], r["raw_row"]) for r in waiting] == [("replaced", 1)]
    counts = company.record(pipeline, 3)
    assert counts["rows_raw"] == counts["rows_silver"] + counts["rows_quarantine"] + counts["rows_repeats"]
    assert counts["money_gold"] == "10990.0000"


def test_a_whole_day_sent_again_with_corrections_can_be_accepted(pipeline):
    company.send(pipeline.store, "FactInternetSales",
                 [company.sale(1000 + n, day=n // 2, SalesAmount="90.0000") for n in range(10)], folder="b")
    assert run(pipeline, company.state_of(2))["status"] == "stopped"
    raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "accepted", reason="prices were wrong")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"
    assert company.record(pipeline, 3)["money_gold"] == "8900.0000"


def test_two_values_for_one_id_in_one_file_wait_even_when_accepted(pipeline):
    lines = [company.sale(9100, day=30), company.sale(9100, day=30, SalesAmount="90.0000"), *good_sales(20)]
    company.send(pipeline.store, "FactInternetSales", lines, folder="b")
    run(pipeline, company.state_of(2))
    raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "accepted", reason="looked at it")
    run(pipeline, company.state_of(3))
    assert orders(pipeline)["SO9100"] == Decimal("100.0000")
    waiting = company.rows(pipeline.store, "silver", "sales_quarantine")
    assert [r["reason"] for r in waiting] == ["id_conflict"]


# --- a file that comes back ----------------------------------------------------------------------

def list_price(pipeline) -> Decimal:
    return company.rows(pipeline.store, "gold", "dim_product")[0]["list_price"]


@pytest.mark.parametrize("folders", [("b", "c"), ("a", "a")])
def test_a_whole_table_file_that_comes_back_counts_as_new(pipeline, folders):
    first = company.company()["DimProduct"]
    second = [company.product(1, "Red Helmet", price="150.0000"), company.product(2, "Blue Helmet")]
    company.send(pipeline.store, "DimProduct", second, folder=folders[0])
    run(pipeline, company.state_of(2))
    assert list_price(pipeline) == Decimal("150.0000")
    company.send(pipeline.store, "DimProduct", first, folder=folders[1])
    end = run(pipeline, company.state_of(3))
    assert end["landed"] == 1 and list_price(pipeline) == Decimal("100.0000")
    assert run(pipeline, company.state_of(4))["landed"] == 0 and list_price(pipeline) == Decimal("100.0000")


# --- roll back -----------------------------------------------------------------------------------

def bad_day(pipeline) -> tuple[str, str]:
    """A wrong file goes live. Returns the good version and the wrong one."""
    first = company.live_version(pipeline.store)
    company.send(pipeline.store, "FactInternetSales", good_sales(1), folder="b")
    return first, run(pipeline, company.state_of(2))["version"]


def test_a_roll_back_withdraws_the_file_so_the_next_file_does_not_bring_it_back(pipeline):
    first, _ = bad_day(pipeline)
    roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    assert "SO9000" not in orders(pipeline)
    company.send(pipeline.store, "FactInternetSales", good_sales(1, start=9500), folder="c")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"
    assert "SO9000" not in orders(pipeline) and "SO9500" in orders(pipeline)


def test_a_release_after_a_roll_back_does_not_bring_the_file_back(pipeline, monkeypatch):
    first, _ = bad_day(pipeline)
    roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    monkeypatch.setattr(steps, "rules_hash", lambda: "another release")
    run(pipeline, company.state_of(3))
    assert "SO9000" not in orders(pipeline)


def test_a_roll_back_during_a_run_wins(pipeline):
    first, _ = bad_day(pipeline)
    company.send(pipeline.store, "FactInternetSales", good_sales(1, start=9500), folder="c")
    slow = until_publish(pipeline, 3)
    roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    slow = steps.publish(pipeline, slow)
    assert slow["status"] == "moved"
    run(pipeline, slow, start="plan")
    assert "SO9000" not in orders(pipeline) and "SO9500" in orders(pipeline)


def test_a_roll_back_undoes_an_acceptance(pipeline):
    first = company.live_version(pipeline.store)
    correction = company.sale(1000, SalesAmount="90.0000")
    company.send(pipeline.store, "FactInternetSales", [correction, *good_sales(20)], folder="b")
    waiting = run(pipeline, company.state_of(2))["version"]
    raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "accepted", reason="by mistake")
    run(pipeline, company.state_of(3))
    roll_back(pipeline.store, waiting, "2026-12-28", "by-hand")
    company.send(pipeline.store, "FactInternetSales", good_sales(1, start=9500), folder="c")
    run(pipeline, company.state_of(4))
    assert orders(pipeline)["SO1000"] == Decimal("100.0000") and "SO9500" in orders(pipeline)
    assert first != waiting


def test_a_roll_back_of_a_fault_in_the_code_holds_every_run_until_a_release(pipeline, monkeypatch):
    first = company.live_version(pipeline.store)
    with monkeypatch.context() as patch:
        patch.setattr(steps, "rules_hash", lambda: "a wrong release")
        run(pipeline, company.state_of(2))
        roll_back(pipeline.store, first, "2026-12-28", "by-hand")
        company.send(pipeline.store, "FactInternetSales", good_sales(1), folder="b")
        held = run(pipeline, company.state_of(3))
        assert held["status"] == "held" and not ended_well(held)
        assert company.live_version(pipeline.store) == first
    assert run(pipeline, company.state_of(4))["status"] == "refreshed" and "SO9000" in orders(pipeline)


def test_a_person_can_lift_the_hold(pipeline, monkeypatch):
    first = company.live_version(pipeline.store)
    monkeypatch.setattr(steps, "rules_hash", lambda: "a good release after all")
    run(pipeline, company.state_of(2))
    roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    assert run(pipeline, company.state_of(3))["status"] == "held"
    raw.decide(pipeline.store, steps.rules_target(), "undecided", reason="the release was right")
    assert run(pipeline, company.state_of(4))["status"] == "refreshed"
    assert company.live_version(pipeline.store) != first


def test_a_roll_back_over_two_full_tables_does_not_stop_at_the_middle_one(pipeline):
    first, second_product = company.live_version(pipeline.store), company.product(2, "Blue Helmet")
    for number, price in ((2, "150.0000"), (3, "160.0000")):
        lines = [company.product(1, "Red Helmet", price=price), second_product]
        company.send(pipeline.store, "DimProduct", lines, folder=str(number))
        run(pipeline, company.state_of(number))
    roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    company.send(pipeline.store, "FactInternetSales", good_sales(1), folder="z")
    run(pipeline, company.state_of(4))
    assert list_price(pipeline) == Decimal("100.0000") and "SO9000" in orders(pipeline)


def test_a_roll_back_without_the_record_of_its_files_changes_nothing(pipeline):
    first, second = bad_day(pipeline)
    pipeline.store._path(f"ops/versions/{first}.json").unlink()
    with pytest.raises(CannotRollBack, match="no record says which files"):
        roll_back(pipeline.store, first, "2026-12-28", "by-hand")
    assert company.live_version(pipeline.store) == second
    assert pipeline.store.keys("ops/decisions/") == []


def test_only_a_version_that_was_live_can_come_back(pipeline):
    with pytest.raises(CannotRollBack):
        roll_back(pipeline.store, "v-never", "2026-12-28", "by-hand")


# --- publish -------------------------------------------------------------------------------------

def test_publish_needs_this_runs_own_balanced_record(pipeline):
    first = company.live_version(pipeline.store)
    company.send(pipeline.store, "FactInternetSales", good_sales(10), folder="b")
    state = steps.plan(pipeline, steps.land(pipeline, company.state_of(2)))
    state = steps.gold(pipeline, steps.silver(pipeline, state))
    assert steps.publish(pipeline, state)["status"] == "unbalanced"
    assert company.live_version(pipeline.store) == first


def test_publish_finds_a_table_changed_after_the_balance(pipeline):
    first = company.live_version(pipeline.store)
    company.send(pipeline.store, "FactInternetSales", good_sales(10), folder="b")
    state = until_publish(pipeline, 2)
    kept = company.rows(pipeline.store, "gold", "fact_sales", state["version"])[:-1]
    write_rows(pipeline.store, table_key("gold", state["version"], "fact_sales"),
               pipeline.contract.gold_columns()["fact_sales"], kept)
    assert steps.publish(pipeline, state)["status"] == "unbalanced"
    assert company.live_version(pipeline.store) == first


def test_a_file_withdrawn_during_a_run_is_not_published_by_it(pipeline):
    company.send(pipeline.store, "FactInternetSales", good_sales(1), folder="b")
    state = until_publish(pipeline, 2)
    raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "withdrawn", reason="wrong file")
    state = steps.publish(pipeline, state)
    assert state["status"] == "moved"
    run(pipeline, state, start="plan")
    assert "SO9000" not in orders(pipeline)


# --- decisions and records -----------------------------------------------------------------------

def test_a_decision_about_something_unknown_is_refused(pipeline):
    with pytest.raises(raw.UnknownTarget):
        raw.decide(pipeline.store, "FactInternetSales-notafile", "withdrawn", reason="typing error")
    assert pipeline.store.keys("ops/decisions/") == []


def test_a_version_cannot_be_withdrawn_only_its_file_or_rolled_back(pipeline):
    with pytest.raises(raw.UnknownTarget, match="roll back"):
        raw.decide(pipeline.store, company.live_version(pipeline.store), "withdrawn", reason="wrong")


def test_a_decision_keeps_its_time_and_the_ones_before_it(pipeline):
    from sales_pipeline.storage import get_json
    target = company.newest_file_id(pipeline.store)
    raw.decide(pipeline.store, target, "withdrawn", reason="one")
    raw.decide(pipeline.store, target, "undecided", reason="two")
    kept = get_json(pipeline.store, f"ops/decisions/{target}.json")
    assert (kept["decision"], kept["reason"], len(kept["decided_at"])) == ("undecided", "two", 29)
    assert [(e["decision"], e["reason"]) for e in kept["history"]] == [("withdrawn", "one")]


def test_a_reason_for_an_order_line_nobody_sold_waits(pipeline):
    lines = [company.line("FactInternetSalesReason", SalesOrderNumber=f"SO{number}", SalesOrderLineNumber=1,
                          SalesReasonKey=1) for number in (*range(1001, 1031), 777)]
    company.send(pipeline.store, "FactInternetSalesReason", lines, folder="b")
    run(pipeline, company.state_of(2))
    waiting = company.rows(pipeline.store, "silver", "sales_quarantine")
    assert [(r["raw_row"], r["reason"]) for r in waiting] == [(31, "unknown_code")]


def test_the_record_of_a_stopped_run_has_its_counts(pipeline):
    company.send(pipeline.store, "FactInternetSales", ["not a sale"], folder="b")
    run(pipeline, company.state_of(2))
    counts = company.record(pipeline, 2)
    assert counts["status"] == "stopped" and counts["rows_raw"] == company.record(pipeline, 1)["rows_raw"] + 1
    assert counts["rows_raw"] == counts["rows_silver"] + counts["rows_quarantine"] + counts["rows_repeats"]
    assert counts["money_silver"] == "9000.0000"
