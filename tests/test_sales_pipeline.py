"""The sales pipeline end to end on a folder, with an invented company (tests/sales_helpers.py)."""

from __future__ import annotations

import hashlib
import threading
from decimal import Decimal

import pytest
import sales_helpers as company

from sales_pipeline import raw, steps
from sales_pipeline.lineage import rows_behind
from sales_pipeline.parquet import table_key, write_rows
from sales_pipeline.publish import CannotRollBack, read_pointer, roll_back
from sales_pipeline.run import ended_well, run
from sales_pipeline.storage import FolderStore, get_json


@pytest.fixture
def pipeline(tmp_path):
    return company.settings(tmp_path)


def state_of(number: int) -> dict:
    return {"run_id": f"run-{number}", "started_at": f"2026-12-28T0{number}:00:00.000+00:00"}


def record(pipeline, number: int) -> dict:
    return get_json(pipeline.store, f"ops/run_balance/run-{number}.json")


def reasons(pipeline, version: str | None = None) -> list[str]:
    return [r["reason"] for r in company.rows(pipeline.store, "silver", "sales_quarantine", version)]


def new_day(count: int = 1, start: int = 9000, **changes) -> list[str]:
    """Order lines of the day after the company's 30 days."""
    return [company.sale(start + n, day=company.DAYS, **changes) for n in range(count)]


# --- the good path ---------------------------------------------------------------------------

def test_a_first_run_publishes_every_gold_table_and_balances(pipeline):
    end = run(pipeline, state_of(1))
    assert ended_well(end) and end["status"] == "refreshed"
    counts = record(pipeline, 1)
    assert counts["status"] == "published"
    sent = sum(len(lines) for lines in company.company().values())
    assert counts["rows_raw"] == counts["rows_silver"] == counts["rows_gold"] == sent
    assert counts["money_silver"] == counts["money_gold"] == "9000.0000"
    assert {t.split("/")[2] for t in pipeline.store.keys(f"gold/{end['version']}/")} == set(
        pipeline.contract.gold_columns())


def test_raw_is_the_exact_copy_and_its_record_says_where_it_came_from(pipeline):
    run(pipeline, state_of(1))
    sent = pipeline.store.get(f"incoming/{company.TESTER}/a/DimCustomer.csv")
    record_ = next(f for f in raw.raw_files(pipeline.store) if f.source_table == "DimCustomer")
    assert pipeline.store.get(record_.raw_key) == sent
    assert record_.sha256 == hashlib.sha256(sent).hexdigest()
    assert (record_.source, record_.arrived_at) == (company.TESTER, state_of(1)["started_at"])


def test_month_totals_use_the_governed_formulas(pipeline):
    run(pipeline, state_of(1))
    months = {(r["month"], r["channel"]): r for r in company.rows(pipeline.store, "gold", "monthly_sales")}
    january = months[("2026-01", "Internet")]
    assert january["total_sales"] == Decimal("6000.00")
    assert (january["total_orders"], january["total_units"]) == (60, 60)
    assert january["total_gross_margin"] == Decimal("2400.00")
    assert january["gross_margin_pct"] == Decimal("40.0")


def test_personal_columns_never_leave_raw(pipeline):
    run(pipeline, state_of(1))
    raw_customer = next(f for f in raw.raw_files(pipeline.store) if f.source_table == "DimCustomer")
    assert b"Person" in pipeline.store.get(raw_customer.raw_key)
    for layer, table in (("silver", "customer"), ("gold", "dim_customer")):
        assert "Person" not in str(company.rows(pipeline.store, layer, table))


# --- the door --------------------------------------------------------------------------------

@pytest.mark.parametrize(("source", "table", "lines", "why"), [
    ("stranger", "DimProduct", [company.product(1, "x")], "not an approved source"),
    (company.TESTER, "Prices", ["1|2"], "not a file of this pipeline"),
    (company.TESTER, "DimProduct", [""], "empty file"),
    ("adventureworks", "DimProduct", [company.product(1, "x")], "not the pinned one"),
])
def test_a_file_that_may_not_enter_is_refused_and_written_down(tmp_path, source, table, lines, why):
    pipeline = company.settings(tmp_path, {})
    company.send(pipeline.store, table, lines, source=source)
    landing = raw.land(pipeline.store, pipeline.contract, "2026-12-28")
    assert landing.landed == [] and why in landing.refused[0]["reason"]
    assert pipeline.store.keys("raw/") == [] and len(pipeline.store.keys("ops/refused_files/")) == 1


def test_the_load_waits_while_a_file_is_missing(tmp_path):
    files = company.company()
    del files["FactResellerSales"]
    end = run(company.settings(tmp_path, files), state_of(1))
    assert end["status"] == "waiting" and end["missing"] == ["FactResellerSales"]


# --- repeats --------------------------------------------------------------------------------

def test_a_repeated_file_is_skipped_and_builds_nothing(pipeline):
    first = run(pipeline, state_of(1))
    before = pipeline.store.keys("")
    company.send(pipeline.store, "FactInternetSales", company.company()["FactInternetSales"], folder="again")
    second = run(pipeline, state_of(2))
    assert second["version"] == first["version"] and second["landed"] == 0
    new = [k for k in pipeline.store.keys("") if k not in before]
    assert new == [f"incoming/{company.TESTER}/again/FactInternetSales.csv"]


def test_a_repeated_row_is_counted_and_adds_no_money(pipeline):
    run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", [company.sale(1000), *new_day()], folder="b")
    run(pipeline, state_of(2))
    counts = record(pipeline, 2)
    assert (counts["rows_repeats"], counts["money_gold"]) == (1, "9100.0000")
    assert counts["rows_raw"] == counts["rows_silver"] + counts["rows_quarantine"] + counts["rows_repeats"]
    repeat = company.rows(pipeline.store, "silver", "sales_repeats")[0]
    assert (repeat["raw_row"], repeat["first_raw_row"]) == (1, 1)
    assert repeat["raw_file"] != repeat["first_raw_file"]


# --- bad rows -------------------------------------------------------------------------------

@pytest.mark.parametrize(("bad", "reason"), [
    (company.sale(8000, day=30, SalesAmount="ten"), "bad_value"),
    (company.sale(8000, day=30, SalesAmount=""), "bad_value"),
    (company.sale(8000, day=30, SalesAmount="NaN"), "bad_value"),
    (company.sale(8000, day=30, SalesAmount="1.00001"), "bad_value"),
    (company.sale(8000, day=30, OrderDate="2026-13-45"), "bad_value"),
    (company.sale(8000, day=30) + "|one field too many", "bad_shape"),
    (company.sale(8000, day=30, ProductKey=999), "unknown_code"),
    (company.sale(1000, SalesAmount="90.0000"), "id_conflict"),
    (company.sale(8000, day=30, UnitPrice="1000.0000"), "odd_price"),
    (company.sale(8000, day=30, SalesAmount="1000.0000"), "odd_price"),
    (company.sale(8000, day=30, SalesAmount="-100.0000"), "odd_price"),
    (company.sale(8000, day=30, OrderQuantity=0), "odd_price"),
])
def test_a_bad_row_waits_with_its_reason_and_the_good_rows_load(pipeline, bad, reason):
    run(pipeline, state_of(1))
    small = [company.sale(9000 + n, day=30 + n % 9) for n in range(18)]
    company.send(pipeline.store, "FactInternetSales", [*small, bad, company.sale(9100, day=39)], folder="b")
    end = run(pipeline, state_of(2))
    assert end["status"] == "refreshed"
    waiting = [(r["source_table"], r["raw_row"], r["reason"])
               for r in company.rows(pipeline.store, "silver", "sales_quarantine")]
    assert waiting == [("FactInternetSales", 19, reason)]
    assert record(pipeline, 2)["money_gold"] == "10900.0000"


def test_a_market_that_doubles_in_one_day_waits(pipeline):
    run(pipeline, state_of(1))                              # every day so far: 200.00
    company.send(pipeline.store, "FactInternetSales",
                 [company.sale(7000 + n, day=30 + n % 5) for n in range(95)], folder="b")
    end = run(pipeline, state_of(2))
    assert end["status"] == "stopped" and set(reasons(pipeline, end["version"])) == {"odd_market_day"}


def test_unusual_values_a_person_accepted_are_loaded(pipeline):
    run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", new_day(5), folder="b")      # 500.00 in one day
    assert run(pipeline, state_of(2))["status"] == "stopped"
    raw.decide(pipeline.store, raw.raw_files(pipeline.store)[-1].id, "accepted", reason="a real sale day")
    assert run(pipeline, state_of(3))["status"] == "refreshed"
    assert record(pipeline, 3)["money_gold"] == "9500.0000"


def test_too_many_bad_rows_stop_the_load_and_yesterday_stays(pipeline):
    first = run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", [*new_day(4), "not a sale"], folder="b")
    end = run(pipeline, state_of(2))
    assert end["status"] == "stopped" and not ended_well(end)
    assert company.live_version(pipeline.store) == first["version"]
    assert record(pipeline, 2)["status"] == "stopped" and "20.0%" in record(pipeline, 2)["message"]
    assert not pipeline.store.keys(f"gold/{end['version']}/")


def test_a_withdrawn_file_no_longer_blocks_the_next_load(pipeline):
    first = run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", ["not a sale"], folder="b")
    assert run(pipeline, state_of(2))["status"] == "stopped"
    raw.decide(pipeline.store, raw.raw_files(pipeline.store)[-1].id, "withdrawn", reason="sent by mistake")
    assert run(pipeline, state_of(3))["version"] == first["version"]


def test_a_new_column_at_the_end_is_kept_in_raw_and_ignored_after(tmp_path):
    files = company.company()
    files["DimProduct"] = [text + "|new" for text in files["DimProduct"]]
    pipeline = company.settings(tmp_path, files)
    assert run(pipeline, state_of(1))["status"] == "refreshed"
    assert reasons(pipeline) == []


# --- balance, switch, repair ----------------------------------------------------------------

def test_a_run_killed_between_silver_and_gold_finishes_when_run_again(pipeline, monkeypatch):
    first = run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", new_day(), folder="b")

    def killed(*_):
        raise MemoryError("the function died")

    with monkeypatch.context() as patch:
        patch.setitem(steps.STEPS, "gold", killed)
        with pytest.raises(MemoryError):
            run(pipeline, state_of(2))
    assert company.live_version(pipeline.store) == first["version"]
    end = run(pipeline, state_of(3))
    assert end["status"] == "refreshed" and company.live_version(pipeline.store) == end["version"]
    assert record(pipeline, 3)["money_gold"] == "9100.0000"


def test_an_unbalanced_run_publishes_nothing(pipeline, monkeypatch):
    first = run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", new_day(), folder="b")
    real_gold = steps.gold

    def loses_a_row(settings, state):
        out = real_gold(settings, state)
        key = table_key("gold", state["version"], "fact_sales")
        kept = company.rows(settings.store, "gold", "fact_sales", state["version"])[:-1]
        write_rows(settings.store, key, settings.contract.gold_columns()["fact_sales"], kept)
        return out

    monkeypatch.setitem(steps.STEPS, "gold", loses_a_row)
    end = run(pipeline, state_of(2))
    assert end["status"] == "unbalanced" and not ended_well(end)
    assert company.live_version(pipeline.store) == first["version"]
    assert record(pipeline, 2)["status"] == "unbalanced"
    assert "fact_sales" in record(pipeline, 2)["message"] and "money" in record(pipeline, 2)["message"]


def test_a_lost_silver_file_is_an_unbalanced_run_not_a_crash(pipeline):
    end = run(pipeline, state_of(1))
    pipeline.store._path(table_key("silver", end["version"], "sales_repeats")).unlink()
    assert steps.balance(pipeline, end)["status"] == "unbalanced"


def test_two_runs_at_once_publish_one_version_and_lose_nothing(pipeline):
    ends, both = {}, threading.Barrier(2)

    def one(number: int) -> None:
        both.wait()
        ends[number] = run(pipeline, state_of(number))

    threads = [threading.Thread(target=one, args=(n,)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert {end["status"] for end in ends.values()} == {"refreshed"}
    assert ends[1]["version"] == ends[2]["version"] == company.live_version(pipeline.store)
    assert read_pointer(pipeline.store).live.published == (ends[1]["version"],)


def test_an_older_run_cannot_replace_a_newer_version(pipeline):
    run(pipeline, state_of(1))
    old = steps.plan(pipeline, steps.land(pipeline, state_of(2)))       # nothing new
    assert old["status"] == "unchanged"
    company.send(pipeline.store, "FactInternetSales", new_day(), folder="b")
    slow = steps.plan(pipeline, steps.land(pipeline, state_of(3)))
    for name in ("silver", "gold", "balance"):
        slow = steps.STEPS[name](pipeline, slow)
    company.send(pipeline.store, "FactInternetSales", new_day(start=9500), folder="c")
    fast = run(pipeline, state_of(4))                                   # has both new files
    slow = steps.publish(pipeline, slow)
    assert slow["status"] == "moved"
    end = run(pipeline, slow, start="plan")
    assert end["version"] == fast["version"] == company.live_version(pipeline.store)


def test_a_total_that_jumps_needs_a_persons_yes(pipeline):
    first = run(pipeline, state_of(1))
    many = [company.store_sale(6000 + n) for n in range(40)]       # 4,000.00 on top of 9,000.00
    company.send(pipeline.store, "FactResellerSales", many, folder="b")
    refused = run(pipeline, state_of(2))
    assert refused["status"] == "refused" and company.live_version(pipeline.store) == first["version"]
    raw.decide(pipeline.store, refused["version"], "accepted", reason="a new shop opened")
    assert run(pipeline, state_of(3))["version"] == refused["version"] == company.live_version(pipeline.store)


def test_a_version_taken_back_is_not_published_again(pipeline):
    first = run(pipeline, state_of(1))
    company.send(pipeline.store, "FactInternetSales", new_day(), folder="b")
    second = run(pipeline, state_of(2))
    roll_back(pipeline.store, first["version"], "2026-12-28", "by-hand")
    assert run(pipeline, state_of(3))["status"] == "refreshed"
    assert company.live_version(pipeline.store) == first["version"] != second["version"]
    with pytest.raises(CannotRollBack):
        roll_back(pipeline.store, "v-never", "2026-12-28", "by-hand")


def test_the_same_files_give_the_same_bytes_in_another_place(pipeline, tmp_path_factory):
    end = run(pipeline, state_of(1))
    other = company.settings(tmp_path_factory.mktemp("other"))
    assert run(other, state_of(2))["version"] == end["version"]
    for key in pipeline.store.keys(f"gold/{end['version']}/"):
        assert pipeline.store.get(key) == other.store.get(key), key


# --- lineage --------------------------------------------------------------------------------

def test_a_month_total_leads_back_to_the_raw_lines(pipeline):
    end = run(pipeline, state_of(1))
    wanted = {"month": "2026-01", "channel": "Internet", "territory_key": 1, "subcategory_key": 1}
    origins = rows_behind(pipeline.store, pipeline.contract, end["version"], wanted, limit=100)
    total = company.rows(pipeline.store, "gold", "monthly_sales")[0]["total_sales"]
    assert sum(o.row["sales_amount"] for o in origins) == total
    sent = (pipeline.store.get(origins[7].raw_file.raw_key) or b"").decode().splitlines()
    assert sent[origins[7].raw_row - 1] == origins[7].raw_line
    assert origins[7].row["order_number"] in origins[7].raw_line


def test_the_folder_store_swaps_only_what_was_read(tmp_path):
    store = FolderStore(tmp_path)
    assert store.swap("gold/live.json", b"1", "") and not store.swap("gold/live.json", b"2", "")
    data, tag = store.read_tagged("gold/live.json")
    assert data == b"1" and store.swap("gold/live.json", b"3", tag)
    assert not store.swap("gold/live.json", b"4", tag)
