"""The sales pipeline: what a file may look like, and what may never slip through (review of 27 Dec 2026)."""

from __future__ import annotations

import io

import pyarrow.parquet as pq
import pytest
import sales_helpers as company

from sales_pipeline import raw
from sales_pipeline.clean import BadRow, RowReader, raw_lines, typed_value
from sales_pipeline.run import run
from samples.load_adventureworks import SOURCE_COLUMNS

SECRET = "asha.rao@example.com"         # an invented person, put where a real one could end up


@pytest.fixture
def pipeline(tmp_path):
    settings = company.settings(tmp_path)
    run(settings, company.state_of(1))
    return settings


def send_bytes(pipeline, data: bytes, table: str = "FactInternetSales", folder: str = "b") -> None:
    pipeline.store.put(f"incoming/{company.TESTER}/{folder}/{table}.csv", data, "text/csv")


def twenty_sales() -> list[str]:
    return [company.sale(9000 + n, day=30 + n % 10) for n in range(20)]


# --- line ends and width -------------------------------------------------------------------------

@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"])
def test_every_kind_of_line_end_loads_every_row(pipeline, line_end):
    send_bytes(pipeline, line_end.join([*twenty_sales(), ""]).encode())
    assert run(pipeline, company.state_of(2))["status"] == "refreshed"
    assert company.record(pipeline, 2)["money_gold"] == "11000.0000"


def test_a_column_added_in_the_middle_publishes_nothing(tmp_path):
    files = company.company()
    files["DimSalesTerritory"] = ["1|NEW|7|France|France|Europe|"]
    end = run(company.settings(tmp_path, files), company.state_of(1))
    assert end["status"] == "stopped" and "DimSalesTerritory" in end["message"]


def test_a_new_column_at_the_end_waits_until_a_person_accepts_the_file(tmp_path):
    files = company.company()
    files["DimProduct"] = [text + "|new" for text in files["DimProduct"]]
    pipeline = company.settings(tmp_path, files)
    assert run(pipeline, company.state_of(1))["status"] == "stopped"
    raw.decide(pipeline.store, company.file_id(pipeline.store, "DimProduct"), "accepted", reason="it is last")
    assert run(pipeline, company.state_of(2))["status"] == "refreshed"
    assert [p["product_name"] for p in company.rows(pipeline.store, "gold", "dim_product")] == ["Red Helmet",
                                                                                               "Blue Helmet"]


def test_the_balance_finds_rows_the_parser_swallowed(pipeline, monkeypatch):
    """The parser is broken on purpose: the balance must not trust it."""
    from sales_pipeline import silver

    def joins_two_lines(data: bytes):
        lines = list(raw_lines(data))
        return iter(lines[:-1]) if len(lines) == 20 else iter(lines)

    send_bytes(pipeline, "\n".join(twenty_sales()).encode())
    monkeypatch.setattr(silver, "raw_lines", joins_two_lines)
    assert run(pipeline, company.state_of(2))["status"] == "unbalanced"


def test_the_balance_counts_separators_so_a_line_rule_shared_by_mistake_is_found(pipeline):
    from sales_pipeline.balance import separator_problem
    good = "\n".join(twenty_sales()).encode()
    assert separator_problem(good, 20, 25) == ""
    assert "separators" in separator_problem(good, 1, 25)           # one line "found" where there are 20


def test_a_line_of_odd_spaces_is_a_row_and_waits(pipeline):
    send_bytes(pipeline, "\n".join([*twenty_sales(), "\u00a0", "  \t "]).encode())
    run(pipeline, company.state_of(2))
    counts = company.record(pipeline, 2)
    assert (counts["status"], counts["rows_quarantine"]) == ("published", 1)


# --- the door ------------------------------------------------------------------------------------

@pytest.mark.parametrize("data", [b"\xef\xbb\xbf", b"\xef\xbb\xbf\r\n", b" \n\t\n", "\u00a0\n".encode()])
def test_a_file_with_nothing_in_it_is_refused_and_hurts_no_later_run(pipeline, data):
    send_bytes(pipeline, data)
    end = run(pipeline, company.state_of(2))
    assert "empty file" in end["refused_files"][0]["reason"]
    send_bytes(pipeline, "\n".join(twenty_sales()).encode(), folder="c")
    run(pipeline, company.state_of(3))
    assert company.record(pipeline, 3)["money_gold"] == "11000.0000"


@pytest.mark.parametrize("encoding", ["latin-1", "utf-16", "utf-16-le"])
def test_a_file_in_another_encoding_is_refused_and_a_person_is_called_once(pipeline, encoding):
    send_bytes(pipeline, "\n".join(twenty_sales()).replace("SO9005", "SO9005\u00e9").encode(encoding))
    end = run(pipeline, company.state_of(2))
    assert end["status"] == "needs_a_person" and "not UTF-8 text" in end["message"]
    assert "not UTF-8 text" in company.record(pipeline, 2)["message"]
    assert run(pipeline, company.state_of(3))["status"] == "refreshed"        # told once, not every day
    send_bytes(pipeline, "\n".join(twenty_sales()).replace("SO9005", "SO9006\u00e9").encode(encoding))
    assert run(pipeline, company.state_of(4))["status"] == "needs_a_person"    # sent again, still wrong


# --- strict values -------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "glue_type"), [
    ("2026-01-31garbage", "date"), ("2026-01-31 23:59:59.999", "date"), ("20260131", "date"),
    ("2026-02-30", "date"), ("1_0", "bigint"), ("\u0663", "bigint"), ("+1", "bigint"), ("9" * 19, "bigint"),
    ("1.0", "bigint"),
    ("1e3", "decimal(19,4)"), ("1E3", "decimal(19,4)"), ("1_000.0", "decimal(19,4)"), ("5.", "decimal(19,4)"),
    ("\u0663.5", "decimal(19,4)"), ("Infinity", "decimal(19,4)"), ("", "decimal(19,4)"),
])
def test_a_value_in_a_loose_form_is_not_read(text, glue_type):
    with pytest.raises(ValueError):
        typed_value(text, glue_type)


def test_the_forms_the_source_really_uses_are_read():
    assert str(typed_value(".8565", "decimal(19,4)")) == "0.8565"
    assert str(typed_value("5.0000000000000003E-2", "decimal(9,4)")) == "0.0500"
    assert str(typed_value("-33.9750", "decimal(19,4)")) == "-33.9750"
    assert typed_value("2010-12-29 00:00:00.000", "date").isoformat() == "2010-12-29"


# --- required columns ----------------------------------------------------------------------------

def test_an_internet_sale_needs_a_customer_and_a_store_sale_needs_a_store(pipeline):
    contract = pipeline.contract
    for table, line, column in (("FactInternetSales", company.sale(1, CustomerKey=""), "customer_key"),
                                ("FactResellerSales", company.store_sale(1, ResellerKey=""), "store_key")):
        reader = RowReader(contract.table_of_file(table), table, len(SOURCE_COLUMNS[table]))
        with pytest.raises(BadRow, match=f"{column} is empty"):
            reader.read(next(raw_lines(line.encode())))


def test_a_required_column_the_file_does_not_have_is_a_bad_row(pipeline):
    table = pipeline.contract.table_of_file("DimCurrency")
    columns = [c.model_copy(update={"source": "NotThere"}) if c.name == "currency_name" else c
               for c in table.columns]
    reader = RowReader(table.model_copy(update={"columns": columns}), "DimCurrency", 3)
    with pytest.raises(BadRow, match="currency_name is not in this file"):
        reader.read(next(raw_lines(b"1|EUR|Euro")))


def test_no_required_gold_column_is_ever_empty(pipeline):
    for name, columns in pipeline.contract.gold_columns().items():
        for row in company.rows(pipeline.store, "gold", name):
            assert not [c.name for c in columns if row[c.name] is None and not c.optional], name


# --- personal data -------------------------------------------------------------------------------

def test_no_personal_value_leaves_raw_not_even_from_a_broken_row(tmp_path):
    """The value stands in every personal column, and in a money column of a broken row."""
    files = company.company()
    personal = dict.fromkeys(["Title", "FirstName", "MiddleName", "LastName", "BirthDate", "Suffix",
                              "EmailAddress", "AddressLine1", "AddressLine2", "Phone",
                              "CustomerAlternateKey"], SECRET)
    good = {"GeographyKey": 1, "MaritalStatus": "S", "Gender": "F", "YearlyIncome": "1.0", "TotalChildren": 0,
            "EnglishEducation": "B", "EnglishOccupation": "C", "HouseOwnerFlag": 0, "NumberCarsOwned": 0,
            "DateFirstPurchase": company.FIRST_DAY, "CommuteDistance": "x", **personal}
    files["DimCustomer"] = [company.line("DimCustomer", CustomerKey=k, **good) for k in range(1, 100)]
    for column in ("YearlyIncome", "TotalChildren", "DateFirstPurchase"):
        files["DimCustomer"].append(company.line("DimCustomer", CustomerKey=500, **{**good, column: SECRET}))
    pipeline = company.settings(tmp_path, files)
    run(pipeline, company.state_of(1))
    assert company.record(pipeline, 1)["rows_quarantine"] == 3
    looked_at = 0
    for key in pipeline.store.keys(""):
        if key.startswith(("incoming/", "raw/")):
            continue
        data, looked_at = pipeline.store.get(key), looked_at + 1
        text = str(pq.read_table(io.BytesIO(data)).to_pylist()) if key.endswith(".parquet") else data.decode()
        assert SECRET not in text and "asha" not in text.lower(), key
    assert looked_at > 60           # silver, gold, live and ops
