"""The sales pipeline: what a person's yes or no covers, and what it does not (second review)."""

from __future__ import annotations

from decimal import Decimal

import pytest
import sales_helpers as company

from sales_pipeline import raw, steps
from sales_pipeline.decisions import LastFile
from sales_pipeline.run import run
from samples.load_adventureworks import SOURCE_COLUMNS

SALES, REASONS = "FactInternetSales", "FactInternetSalesReason"


def two_products(tmp_path, *, of_product_2: tuple[int, ...] = (10,)):
    """The invented company, live, with some orders of product 2 (order SO10xx for each xx)."""
    files = company.company()
    for n in of_product_2:
        files[SALES][n] = company.sale(1000 + n, day=n // 2, ProductKey=2)
    pipeline = company.settings(tmp_path, files)
    run(pipeline, company.state_of(1))
    return pipeline


@pytest.fixture
def pipeline(tmp_path):
    return two_products(tmp_path)


def orders(pipeline) -> dict[str, Decimal]:
    return {r["order_number"]: r["sales_amount"] for r in company.rows(pipeline.store, "gold", "fact_sales")}


def waiting(pipeline, version: str | None = None) -> list[tuple[int, str, str]]:
    return [(r["raw_row"], r["reason"], r["detail"])
            for r in company.rows(pipeline.store, "silver", "sales_quarantine", version)]


def good_sales(count: int, start: int = 9000) -> list[str]:
    return [company.sale(start + n, day=30 + n % 10) for n in range(count)]


def reason(number: int) -> str:
    return company.line(REASONS, SalesOrderNumber=f"SO{number}", SalesOrderLineNumber=1, SalesReasonKey=1)


# --- 1. a yes to a version lasts ----------------------------------------------------------------

def without_product_2(pipeline) -> str:
    """A new product file lacks product 2; the version is refused, and a person accepts it."""
    company.send(pipeline.store, "DimProduct", [company.product(1, "Red Helmet")], folder="b")
    refused = run(pipeline, company.state_of(2))
    assert refused["status"] == "refused"
    raw.decide(pipeline.store, refused["version"], "accepted", reason="product 2 is really gone")
    return refused["version"]


def test_a_yes_to_a_version_still_counts_when_the_next_days_file_came_first(pipeline):
    accepted = without_product_2(pipeline)
    company.send(pipeline.store, SALES, good_sales(2), folder="c")
    end = run(pipeline, company.state_of(3))
    assert end["version"] != accepted == raw.decisions(pipeline.store).popitem()[0]
    assert company.live_version(pipeline.store) == end["version"]
    assert "SO1010" not in orders(pipeline) and {"SO9000", "SO9001"} <= set(orders(pipeline))


def promotion(key: int) -> str:
    return company.line("DimPromotion", PromotionKey=key, EnglishPromotionName="Sale", DiscountPct="0.0",
                        EnglishPromotionType="x", EnglishPromotionCategory="x",
                        StartDate=company.FIRST_DAY, EndDate=company.FIRST_DAY)


def test_a_yes_does_not_cover_other_live_sales_that_would_disappear(tmp_path):
    """The accepted version loses product 2's sale. The next day a promotion is missing as well."""
    files = company.company()
    files[SALES][10] = company.sale(1010, day=5, ProductKey=2)
    files[SALES][12] = company.sale(1012, day=6, PromotionKey=2)
    files["DimPromotion"] = [promotion(1), promotion(2)]
    pipeline = company.settings(tmp_path, files)
    first = run(pipeline, company.state_of(1))["version"]
    without_product_2(pipeline)
    company.send(pipeline.store, "DimPromotion", [promotion(1)], folder="c")
    end = run(pipeline, company.state_of(3))
    assert end["status"] == "refused" and "2 live rows of fact_sales" in end["message"]
    assert company.live_version(pipeline.store) == first


def test_a_yes_covers_only_the_lost_sales_it_was_given_for(tmp_path, monkeypatch):
    """Same files, one sale more: a second lost sale asks again, although every accepted file is there."""
    pipeline = two_products(tmp_path)
    first = company.live_version(pipeline.store)
    without_product_2(pipeline)
    company.send(pipeline.store, SALES, good_sales(2), folder="c")
    from sales_pipeline.silver import SilverBuilder
    build = SilverBuilder.build

    def loses_one_more(self, files):
        silver = build(self, files)
        gone = silver.tables["sales"].pop(0)
        silver.quarantine.append({"source_table": SALES, "raw_file": gone["raw_file"],
                                  "raw_row": gone["raw_row"], "reason": "bad_value", "detail": "a test"})
        return silver

    monkeypatch.setattr(SilverBuilder, "build", loses_one_more)
    end = run(pipeline, company.state_of(3))
    assert end["status"] == "refused" and "2 live rows of fact_sales" in end["message"]
    assert company.live_version(pipeline.store) == first


def test_a_yes_to_a_jump_does_not_allow_the_next_jump(pipeline):
    first = company.live_version(pipeline.store)
    many = [company.store_sale(6000 + n) for n in range(40)]            # 4,000.00 on top of 9,000.00
    company.send(pipeline.store, "FactResellerSales", many, folder="b")
    refused = run(pipeline, company.state_of(2))
    raw.decide(pipeline.store, refused["version"], "accepted", reason="a new shop opened")
    more = [company.store_sale(7000 + n) for n in range(40)]            # and 4,000.00 again, unseen
    company.send(pipeline.store, "FactResellerSales", more, folder="c")
    assert run(pipeline, company.state_of(3))["status"] == "refused"
    assert company.live_version(pipeline.store) == first


def test_a_yes_given_to_other_rules_does_not_count(pipeline, monkeypatch):
    without_product_2(pipeline)
    monkeypatch.setattr(steps, "rules_hash", lambda: "another release")
    assert run(pipeline, company.state_of(3))["status"] == "refused"


def new_promotion_and_its_sale(pipeline) -> str:
    """The next day: promotion 2, and sales, one of them under it. Returns the promotion file's id."""
    company.send(pipeline.store, "DimPromotion", [promotion(1), promotion(2)], folder="c")
    sales = [*good_sales(20), company.sale(9900, day=29, PromotionKey=2)]
    company.send(pipeline.store, SALES, sales, folder="c")
    run(pipeline, company.state_of(4))
    assert "SO9900" in orders(pipeline)
    return next(f.id for f in raw.raw_files(pipeline.store)
                if f.source_table == "DimPromotion" and f.arrived_at.startswith("2026-12-28T04"))


def test_a_yes_ends_when_another_version_has_gone_live(pipeline):
    """The accepted version went live. Weeks later another live sale would disappear: ask again."""
    without_product_2(pipeline)
    run(pipeline, company.state_of(3))
    promotions = new_promotion_and_its_sale(pipeline)
    raw.decide(pipeline.store, promotions, "withdrawn", reason="its discount is wrong")
    end = run(pipeline, company.state_of(5))
    assert end["status"] == "refused" and "1 live row of fact_sales" in end["message"]
    assert "SO9900" in orders(pipeline)


def test_a_yes_to_the_version_that_is_live_allows_nothing_later(pipeline):
    raw.decide(pipeline.store, company.live_version(pipeline.store), "accepted", reason="looks fine")
    promotions = new_promotion_and_its_sale(pipeline)
    raw.decide(pipeline.store, promotions, "withdrawn", reason="its discount is wrong")
    assert run(pipeline, company.state_of(5))["status"] == "refused"
    assert "SO9900" in orders(pipeline)


# --- 2. the last file of a table -----------------------------------------------------------------

def test_the_only_file_of_a_table_cannot_be_withdrawn(pipeline):
    only = company.file_id(pipeline.store, REASONS)
    with pytest.raises(LastFile, match="only file of FactInternetSalesReason"):
        raw.decide(pipeline.store, only, "withdrawn", reason="belongs to the wrong sales file")
    company.send(pipeline.store, REASONS, [reason(1001)], folder="b")
    run(pipeline, company.state_of(2))
    raw.decide(pipeline.store, only, "withdrawn", reason="the right file is here now")
    with pytest.raises(LastFile):
        raw.decide(pipeline.store, company.newest_file_id(pipeline.store), "withdrawn", reason="this too")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"


# --- 3. rows that wait with their parent ---------------------------------------------------------

@pytest.mark.parametrize("parent", [
    company.sale(9900, day=30, UnitPrice="5000.0000", SalesAmount="5000.0000"),     # odd_price
    company.sale(9900, day=30, SalesAmount="ten"),                                  # bad_value
    company.sale(9900, day=30, ProductKey=9),                                       # unknown_code
])
def test_a_row_that_waits_only_for_its_parent_is_not_counted_against_its_file(pipeline, parent):
    company.send(pipeline.store, SALES, [*good_sales(20), parent], folder="b")
    company.send(pipeline.store, REASONS, [*(reason(9000 + n) for n in range(9)), reason(9900)], folder="b")
    end = run(pipeline, company.state_of(2))
    assert end["status"] == "needs_a_person" and "SO9000" in orders(pipeline)
    assert [r[1] for r in waiting(pipeline)].count("unknown_code") >= 1 and len(waiting(pipeline)) == 2


def test_a_row_whose_parent_never_came_still_counts(pipeline):
    company.send(pipeline.store, REASONS, [*(reason(1001 + n) for n in range(9)), reason(777)], folder="b")
    assert run(pipeline, company.state_of(2))["status"] == "stopped"


def test_a_row_with_a_second_fault_of_its_own_still_counts(pipeline):
    """Its sale waits, but its reason code does not exist anywhere."""
    odd = company.sale(9900, day=30, UnitPrice="5000.0000", SalesAmount="5000.0000")
    company.send(pipeline.store, SALES, [*good_sales(20), odd], folder="b")
    wrong = company.line(REASONS, SalesOrderNumber="SO9900", SalesOrderLineNumber=1, SalesReasonKey=99)
    company.send(pipeline.store, REASONS, [*(reason(9000 + n) for n in range(9)), wrong], folder="b")
    assert run(pipeline, company.state_of(2))["status"] == "stopped"


# --- 4. what "accepted" covers -------------------------------------------------------------------

def test_a_correction_with_an_odd_price_says_so_before_anyone_accepts_it(pipeline):
    lines = [company.sale(1000, SalesAmount="1000.0000", UnitPrice="1000.0000"),
             company.sale(1001, SalesAmount="90.0000"), *good_sales(38)]
    company.send(pipeline.store, SALES, lines, folder="b")
    version = run(pipeline, company.state_of(2))["version"]
    odd, usual = waiting(pipeline, version)
    assert odd[:2] == (1, "id_conflict") and "odd_price: unit_price 1000.0000" in odd[2]
    assert usual[:2] == (2, "id_conflict") and "odd" not in usual[2]


@pytest.mark.parametrize("table", sorted(SOURCE_COLUMNS))
@pytest.mark.parametrize("between", ["|", "\v", "\x85"])
def test_no_file_with_its_rows_on_one_line_can_be_accepted_into_losing_rows(tmp_path, table, between):
    """Two rows and all rows on one line, for each of the 14 tables: accepted or not, nothing loads."""
    files = company.company()
    files[table] = [between.join([files[table][0], files[table][-1]])]
    pipeline = company.settings(tmp_path, files)
    run(pipeline, company.state_of(1))
    raw.decide(pipeline.store, company.file_id(pipeline.store, table), "accepted", reason="looked at it")
    assert run(pipeline, company.state_of(2))["status"] == "stopped"


def test_an_accepted_file_may_have_the_contracts_number_of_extra_fields_and_no_more(tmp_path):
    allowed = company.open_contract().limits.extra_fields
    assert 0 < allowed < min(len(columns) for columns in SOURCE_COLUMNS.values()) - 1
    for extra, status in ((allowed, "refreshed"), (allowed + 1, "stopped")):
        files = company.company()
        files["DimProduct"] = [text + "|new" * extra for text in files["DimProduct"]]
        pipeline = company.settings(tmp_path / str(extra), files)
        run(pipeline, company.state_of(1))
        raw.decide(pipeline.store, company.file_id(pipeline.store, "DimProduct"), "accepted", reason="ok")
        assert run(pipeline, company.state_of(2))["status"] == status


# --- 6. publish tried again ----------------------------------------------------------------------

def test_publish_tried_again_after_a_refusal_says_refused_again(pipeline):
    company.send(pipeline.store, "DimProduct", [company.product(1, "Red Helmet")], folder="b")
    state = steps.plan(pipeline, steps.land(pipeline, company.state_of(2)))
    for name in ("silver", "gold", "balance"):
        state = steps.STEPS[name](pipeline, state)
    first = steps.publish(pipeline, state)
    record = company.record(pipeline, 2)
    assert first["status"] == steps.publish(pipeline, state)["status"] == "refused"
    assert company.record(pipeline, 2) == record and record["status"] == "refused"


# --- 7. a withdrawn file that comes back ---------------------------------------------------------

@pytest.mark.parametrize("table", [SALES, "DimProduct"])
def test_a_withdrawn_file_that_is_sent_again_calls_a_person_once(pipeline, table):
    lines = {SALES: good_sales(3), "DimProduct": [company.product(1, "Red Helmet", price="150.0000"),
                                                  company.product(2, "Blue Helmet")]}[table]
    company.send(pipeline.store, table, lines, folder="b")
    run(pipeline, company.state_of(2))
    file = company.newest_file_id(pipeline.store)
    raw.decide(pipeline.store, file, "withdrawn", reason="thought it was wrong")
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"      # the old copy says nothing
    before = company.live_version(pipeline.store)
    company.send(pipeline.store, table, lines, folder="again")
    end = run(pipeline, company.state_of(4))
    assert end["status"] == "needs_a_person" and "a person withdrew" in end["message"]
    assert company.live_version(pipeline.store) == before
    assert run(pipeline, company.state_of(5))["status"] == "refreshed"
    raw.decide(pipeline.store, file, "undecided", reason="it was right")
    assert run(pipeline, company.state_of(6))["status"] == "refreshed"
    assert company.live_version(pipeline.store) != before


def test_the_runbooks_way_to_take_out_sales_whose_reasons_share_a_file(pipeline):
    """A new reasons file without the wrong ones, then the old one and the wrong sales are withdrawn."""
    company.send(pipeline.store, SALES, good_sales(2), folder="b")
    company.send(pipeline.store, REASONS, [reason(n) for n in (*range(1001, 1040), 9000)], folder="b")
    assert run(pipeline, company.state_of(2))["status"] == "refreshed"
    wrong = [f.id for f in raw.raw_files(pipeline.store) if f.arrived_at.startswith("2026-12-28T02")]
    company.send(pipeline.store, REASONS, [reason(n) for n in range(1001, 1040)], folder="c")
    run(pipeline, company.state_of(3))
    for file in wrong:
        raw.decide(pipeline.store, file, "withdrawn", reason="wrong sales")
    assert run(pipeline, company.state_of(4))["status"] == "refreshed" and "SO9000" not in orders(pipeline)
    assert len(company.rows(pipeline.store, "gold", "fact_sales_reason")) == 1 + 39
    assert waiting(pipeline) == []
