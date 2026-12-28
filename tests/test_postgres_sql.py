"""The translation from SQLite's SELECT to Postgres's: names, meaning, and what is refused. No database."""

from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("sqlglot")

from agentic_reporting.postgres_sql import CannotTranslate, to_postgres
from agentic_reporting.warehouse import Target

COLUMNS = frozenset({"orderdate", "salesamount", "channel", "productkey"})


def translate(sql: str) -> str:
    return to_postgres(sql, Target("sales_v1", COLUMNS, 201))


def test_tables_get_the_schema_of_the_version_and_a_with_name_does_not():
    out = translate('WITH big AS (SELECT * FROM "FactSales") SELECT COUNT(*) FROM big')
    assert "FROM sales_v1.factsales" in out
    assert "FROM big" in out


def test_a_query_without_a_limit_gets_the_row_limit_and_an_own_limit_stays():
    assert translate("SELECT Channel FROM FactSales").endswith("LIMIT 201")
    assert translate("SELECT Channel FROM FactSales LIMIT 5").endswith("LIMIT 5")


def test_groups_come_back_in_the_order_of_their_keys():
    assert "ORDER BY channel" in translate("SELECT Channel, SUM(SalesAmount) FROM FactSales GROUP BY Channel")
    own = translate("SELECT Channel, SUM(SalesAmount) AS s FROM FactSales GROUP BY Channel ORDER BY s DESC")
    assert own.count("ORDER BY") == 1


def test_an_alias_in_having_becomes_its_expression():
    out = translate("SELECT Channel, SUM(SalesAmount) AS sales FROM FactSales GROUP BY 1 HAVING sales > 5")
    assert "HAVING (SUM(salesamount)) > 5" in out


def test_a_column_wins_over_an_alias_of_the_same_name():
    out = translate("SELECT SUM(SalesAmount) AS SalesAmount FROM FactSales WHERE SalesAmount > 5")
    assert "WHERE salesamount > 5" in out


def test_a_function_inside_another_is_translated_too():
    out = translate("SELECT ROUND(100.0 * SUM(Channel = 'Internet') / COUNT(*), 1) FROM FactSales")
    assert "SUM(CAST((channel = 'Internet') AS INT))" in out
    assert "NULLIF(COUNT(*), 0)" in out


@pytest.mark.parametrize("sql", [
    "SELECT julianday(OrderDate) FROM FactSales",
    "SELECT strftime('%s', OrderDate) FROM FactSales",
    "SELECT date(OrderDate, 'weekday 0') FROM FactSales",
    "SELECT date(OrderDate, Channel) FROM FactSales",
    "SELECT total(SalesAmount) FROM FactSales",
    "SELECT COUNT(*) FROM main.FactSales",
])
def test_what_has_no_equal_meaning_is_refused(sql):
    with pytest.raises(CannotTranslate):
        translate(sql)


def test_a_refusal_is_a_database_error_so_the_sql_writer_repairs_it():
    assert issubclass(CannotTranslate, sqlite3.DatabaseError)
