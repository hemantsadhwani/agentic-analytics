"""The translation from SQLite's SELECT to Postgres's: names, meaning, and what is refused. No database."""

from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("sqlglot")

from agentic_reporting.data.postgres_sql import CannotTranslate, to_postgres
from agentic_reporting.data.warehouse import Target

COLUMNS = {"orderdate": "text", "salesamount": "real", "channel": "text", "productkey": "whole",
           "orderquantity": "whole", "unclear": None}


def translate(sql: str) -> str:
    return to_postgres(sql, Target("sales_v1", COLUMNS, 201))


def test_tables_get_the_schema_of_the_version_and_a_with_name_does_not():
    out = translate('WITH big AS (SELECT * FROM "FactSales") SELECT COUNT(*) FROM big')
    assert 'FROM "sales_v1"."factsales"' in out
    assert 'FROM "big"' in out


def test_a_query_without_a_limit_gets_the_row_limit_and_an_own_limit_stays():
    assert translate("SELECT Channel FROM FactSales").endswith("LIMIT 201")
    assert translate("SELECT Channel FROM FactSales LIMIT 5").endswith("LIMIT 5")


def test_an_own_limit_never_brings_more_rows_than_the_app_reads():
    assert translate("SELECT Channel FROM FactSales LIMIT 1000000").endswith("LIMIT 201")
    assert translate("SELECT Channel FROM FactSales LIMIT 1000000 OFFSET 3").endswith("LIMIT 201 OFFSET 3")


def test_groups_come_back_in_the_order_of_their_keys():
    out = translate("SELECT Channel, SUM(SalesAmount) FROM FactSales GROUP BY Channel")
    assert 'ORDER BY "channel" NULLS FIRST' in out
    own = translate("SELECT Channel, SUM(SalesAmount) AS s FROM FactSales GROUP BY Channel ORDER BY s DESC")
    assert own.count("ORDER BY") == 1


def test_an_alias_in_having_becomes_its_expression():
    out = translate("SELECT Channel, SUM(SalesAmount) AS sales FROM FactSales GROUP BY 1 HAVING sales > 5")
    assert 'HAVING (SUM("salesamount")) > 5' in out


def test_a_column_wins_over_an_alias_of_the_same_name():
    out = translate("SELECT SUM(SalesAmount) AS SalesAmount FROM FactSales WHERE SalesAmount > 5")
    assert 'WHERE "salesamount" > 5' in out


def test_a_value_named_in_a_with_wins_over_an_alias_of_the_same_name():
    out = translate("WITH y AS (SELECT SUM(SalesAmount) AS sales FROM FactSales) "
                    "SELECT ROUND(sales / 1000000, 2) AS sales FROM y WHERE sales > 20000000")
    assert 'WHERE "sales" > 20000000' in out


def test_an_alias_does_not_reach_into_a_subquery():
    out = translate("SELECT SalesAmount AS pk FROM FactSales WHERE ProductKey IN "
                    "(SELECT pk FROM (SELECT ProductKey AS pk FROM DimProduct))")
    assert '(SELECT "pk" FROM (SELECT "productkey" AS "pk"' in out


@pytest.mark.parametrize("name", ["version()", "pg_sleep(2)", "(select count(*) from pg_catalog.pg_roles)"])
def test_a_name_in_quotes_never_becomes_sql(name):
    assert f"SELECT '{name}'" in translate(f'SELECT "{name}" FROM DimProduct')
    assert f'AS "{name}"' in translate(f'SELECT Channel AS "{name}" FROM DimProduct')
    assert f'AS "p, {name}"' in translate(f'SELECT Channel FROM DimProduct AS "p, {name}"')


def test_not_like_stays_not_like():
    assert "NOT ILIKE '%Bike%'" in translate("SELECT Channel FROM FactSales WHERE Channel NOT LIKE '%Bike%'")


def test_a_function_inside_another_is_translated_too():
    out = translate("SELECT ROUND(100.0 * SUM(Channel = 'Internet') / COUNT(*), 1) FROM FactSales")
    assert """SUM(CAST(("channel" = 'Internet') AS INT))""" in out
    assert "NULLIF(COUNT(*), 0)" in out


@pytest.mark.parametrize("sql", [
    "SELECT julianday(OrderDate) FROM FactSales",
    "SELECT strftime('%s', OrderDate) FROM FactSales",
    "SELECT date(OrderDate, 'weekday 0') FROM FactSales",
    "SELECT date(OrderDate, Channel) FROM FactSales",
    "SELECT total(SalesAmount) FROM FactSales",
    "SELECT COUNT(*) FROM main.FactSales",
    "SELECT hex(Channel) FROM FactSales",
    "SELECT json_extract(Channel, '$') FROM FactSales",
    "SELECT Channel COLLATE NOCASE FROM FactSales",
    "SELECT CURRENT_TIMESTAMP FROM FactSales",
    "SELECT SUM(Unclear) / COUNT(*) FROM FactSales",
    "SELECT CAST(Unclear AS INTEGER) FROM FactSales",
    "SELECT CAST(SalesAmount AS TEXT) FROM FactSales",
    "SELECT SalesAmount || ' euros' FROM FactSales",
    "SELECT Channel FROM FactSales GROUP BY 1 HAVING SUM(SalesAmount) > '1000'",
    "SELECT substr(Channel, OrderQuantity) FROM FactSales",
    "SELECT Channel FROM FactSales LIMIT OrderQuantity",
])
def test_what_has_no_equal_meaning_is_refused(sql):
    with pytest.raises(CannotTranslate):
        translate(sql)


def test_a_refusal_is_a_database_error_so_the_sql_writer_repairs_it():
    assert issubclass(CannotTranslate, sqlite3.DatabaseError)
