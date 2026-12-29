"""Questions answered from the warehouse: load, names file, locks, switching (``warehouse_helpers.py``)."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sales_helpers as company
from warehouse_helpers import empty_warehouse

from agentic_reporting.agents.investigation.long import choose
from agentic_reporting.data import warehouse, warehouse_write
from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import build_schema_graph
from agentic_reporting.data.warehouse_write import Readers
from sales_pipeline import publish
from sales_pipeline.run import run
from sales_pipeline.steps import Settings
from sales_pipeline.today_db import build_today_db
from sales_pipeline.warehouse_load import NAMES_KEY, LoadMismatch, Warehouse, _check, load_live

psycopg = pytest.importorskip("psycopg")
TABLES = "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'sales\\_v%'"


@pytest.fixture
def url():
    with empty_warehouse() as address:
        yield address


@pytest.fixture
def shop(url, tmp_path):
    """The invented company, published and loaded. Returns its settings and a copy of the names file."""
    settings = company.settings(tmp_path / "store")
    settings = Settings(settings.store, settings.contract, Warehouse(url))
    assert run(settings)["status"] == "refreshed"
    return settings, names_file(settings, tmp_path)


def names_file(settings, folder):
    path = folder / f"names_{uuid4().hex[:6]}.sqlite"
    path.write_bytes(settings.store.get(NAMES_KEY))
    return path


def kinds(rows):
    return [[type(cell).__name__ for cell in row] for row in rows]


def schemas(url):
    with psycopg.connect(url) as connection:
        return {row[0] for row in connection.execute(TABLES)}


@pytest.mark.parametrize("sql", [
    "SELECT Channel, ROUND(SUM(SalesAmount), 2) AS Sales, SUM(OrderQuantity) AS Units "
    "FROM FactSales GROUP BY 1",
    "SELECT strftime('%Y-W%W', OrderDate) AS week, COUNT(DISTINCT SalesOrderNumber) "
    "FROM FactSales GROUP BY 1",
    "SELECT date(MAX(OrderDate), '-9 days'), date(MIN(OrderDate), '+1 month'), "
    "date('2026-01-31', '+1 month') FROM FactSales",
    "SELECT date(OrderDate, 'start of month', '+1 month', '-1 day') AS last FROM FactSales GROUP BY 1",
    "SELECT EnglishProductName FROM DimProduct WHERE EnglishProductName LIKE '%helmet%' ORDER BY 1",
    "SELECT SUM(OrderQuantity) / 7, SUM(OrderQuantity) / 7.0, 1 / (COUNT(*) - COUNT(*)) FROM FactSales",
    "SELECT AVG(OrderQuantity), SUM(Channel = 'Internet'), MAX(MAX(SalesAmount), 5) FROM FactSales",
    "SELECT substr(OrderDate, 1, 4) || '-Q' || ((CAST(substr(OrderDate, 6, 2) AS INTEGER) + 2) / 3) AS q, "
    "COUNT(*) AS lines FROM FactSales GROUP BY q HAVING lines > 1",
    "SELECT SUM(SalesAmount) FROM FactSales WHERE OrderDate > '2030-01-01'",
    "SELECT EnglishProductName FROM DimProduct WHERE EnglishProductName NOT LIKE '%helmet%' ORDER BY 1",
    "WITH y AS (SELECT Channel, SUM(SalesAmount) AS sales FROM FactSales GROUP BY 1) "
    "SELECT Channel, sales / 100 AS sales FROM y WHERE sales > 100",
    "SELECT EnglishProductName AS pk FROM DimProduct WHERE ProductKey IN "
    "(SELECT pk FROM (SELECT ProductKey AS pk FROM DimProduct WHERE Color = 'Red')) ORDER BY 1",
    "SELECT CAST(AVG(SalesAmount) * 0.0199 AS INTEGER), CAST(-1.9 AS INTEGER), CAST('7' AS INTEGER) "
    "FROM FactSales",
    "SELECT SUM(n) / 7, SUM(n) * 10 / COUNT(*) FROM "
    "(SELECT OrderDate, COUNT(*) AS n FROM FactSales GROUP BY 1)",
    "SELECT OrderDate, COUNT(*) * 100 / SUM(COUNT(*)) OVER () AS share FROM FactSales GROUP BY 1",
    "SELECT substr(OrderDate, -2), substr(OrderDate, 1, 4) FROM FactSales GROUP BY 1, 2",
    "SELECT ROUND(SUM(SalesAmount), -2), MAX(NULL, 5), MIN(3, 5) FROM FactSales",
    "SELECT ProductSubcategoryKey, COUNT(*) FROM DimProduct GROUP BY 1 LIMIT 2",
    "SELECT Channel = 'Internet', COUNT(*) FROM FactSales GROUP BY 1",
    "SELECT 'b' AS name UNION SELECT Channel FROM FactSales UNION SELECT 'a'",
    'SELECT "version()" AS "Total ($)", SUM(SalesAmount) FROM FactSales WHERE Channel = "Internet"',
])
def test_the_same_answer_as_a_full_file(shop, tmp_path, sql):
    settings, names = shop
    version = publish.read_pointer(settings.store).live.version
    full = build_today_db(settings.store, settings.contract, version, tmp_path / "full.sqlite")
    today, new = run_query(full, sql), run_query(names, sql)
    assert new.columns == today.columns
    assert new.rows == today.rows
    assert kinds(new.rows) == kinds(today.rows)


def test_the_names_file_has_names_but_no_sale_and_no_customer(shop):
    _, names = shop
    con = sqlite3.connect(names)
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("DimProduct", "FactSales", "FactInternetSalesReason", "DimCustomer")}
    con.close()
    assert counts == {"DimProduct": 2, "FactSales": 0, "FactInternetSalesReason": 0, "DimCustomer": 0}


def test_the_model_never_sees_the_extra_table(shop):
    graph = build_schema_graph(shop[1])
    assert "table:FactSales" in graph
    assert f"table:{warehouse.PUBLISHED}" not in graph


def test_a_table_outside_the_question_is_refused_before_anything_runs(shop, monkeypatch):
    monkeypatch.setattr(warehouse, "read_rows", lambda *_: pytest.fail("the warehouse was asked"))
    with pytest.raises(sqlite3.DatabaseError, match="prohibited|not authorized"):
        run_query(shop[1], "SELECT COUNT(*) FROM DimCustomer", allowed_tables={"FactSales"})


def test_a_line_for_reading_refuses_to_write(shop, monkeypatch):
    with pytest.raises(sqlite3.DatabaseError, match="read-only transaction"):
        monkeypatch.setattr("agentic_reporting.data.postgres_sql.to_postgres",
                            lambda *_: "CREATE TABLE t (a int)")
        run_query(shop[1], "SELECT COUNT(*) FROM FactSales")


def test_the_reader_role_can_read_and_not_write(shop, url):
    settings, _ = shop
    role = f"reader_{uuid4().hex[:6]}"
    load_live(settings.store, settings.contract, Warehouse(url, Readers(role)))
    schema = next(iter(schemas(url)))
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(f"SET ROLE {role}")
        assert connection.execute(f"SELECT COUNT(*) FROM {schema}.factsales").fetchone()[0] > 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(f"DELETE FROM {schema}.fact_sales")
        connection.execute("RESET ROLE")
        connection.execute(f"DROP OWNED BY {role}")
        connection.execute(f"DROP ROLE {role}")


def test_an_app_on_the_version_before_keeps_reading_it(shop, url, tmp_path):
    settings, old_names = shop
    sql = "SELECT COUNT(*) FROM FactSales"
    before = run_query(old_names, sql).rows[0][0]
    company.send(settings.store, "FactInternetSales", [company.sale(9001, day=29)], "later")
    assert run(settings)["status"] == "refreshed"
    assert run_query(old_names, sql).rows[0][0] == before
    assert run_query(names_file(settings, tmp_path), sql).rows[0][0] == before + 1
    company.send(settings.store, "FactInternetSales", [company.sale(9002, day=29)], "last")
    run(settings)
    company.send(settings.store, "FactInternetSales", [company.sale(9003, day=29)], "fourth")
    run(settings)
    assert len(schemas(url)) == 3


def test_a_load_that_died_halfway_starts_that_version_again(shop, url):
    settings, _ = shop
    schema = next(iter(schemas(url)))
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(f"DROP TABLE {schema}.load_done")
        connection.execute(f"DELETE FROM {schema}.fact_sales")
    assert load_live(settings.store, settings.contract, settings.warehouse) == schema
    with psycopg.connect(url) as connection:
        assert connection.execute(f"SELECT COUNT(*) FROM {schema}.fact_sales").fetchone()[0] > 0


def test_a_missing_row_stops_the_load(shop, url):
    settings, _ = shop
    table = settings.contract.table_of_file("DimProduct")
    rows = company.rows(settings.store, "gold", "dim_product")
    schema = next(iter(schemas(url)))
    with psycopg.connect(url, autocommit=True) as connection, pytest.raises(LoadMismatch):
        _check(connection, f"{schema}.dim_product", table.columns, rows[:-1])


def test_a_big_table_is_copied_over_a_few_kept_connections(url, monkeypatch):
    opened = []
    monkeypatch.setattr(warehouse_write, "connect",
                        lambda *a, **k: opened.append(1) or warehouse.connect(*a, **k))
    with psycopg.connect(url, autocommit=True) as owner:
        owner.execute("CREATE TABLE many (n integer PRIMARY KEY)")
        warehouse_write.copy_rows(url, "many", ["n"], [[n] for n in range(41_000)])       # 21 batches
        assert owner.execute("SELECT COUNT(*), SUM(n) FROM many").fetchone() == (41_000, sum(range(41_000)))
    assert len(opened) == warehouse_write.CONNECTIONS


def test_a_connection_that_does_not_open_in_time_is_tried_again(url, monkeypatch):
    really, tries = psycopg.connect, []

    def slow_twice(*args, **kwargs):
        tries.append(1)
        if len(tries) < 3:
            raise psycopg.errors.ConnectionTimeout("connection timeout expired")
        return really(*args, **kwargs)
    monkeypatch.setattr(psycopg, "connect", slow_twice)
    warehouse.connect(url).close()
    assert len(tries) == 3


def test_a_warehouse_that_never_opens_is_an_error(monkeypatch):
    def never(*args, **kwargs):
        raise psycopg.errors.ConnectionTimeout("connection timeout expired")
    monkeypatch.setattr(psycopg, "connect", never)
    with pytest.raises(psycopg.errors.ConnectionTimeout):
        warehouse.connect("postgresql://nobody@localhost/none")


COLUMN_TYPES = ("SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = 'fact_sales'")
FIRST_IN_KEY = ("SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                "AND a.attnum = i.indkey[0] WHERE i.indisprimary AND i.indrelid = %s::regclass")


def test_the_sales_rows_lie_in_date_order_so_a_month_is_found_at_once(shop, url):
    schema = next(iter(schemas(url)))
    with psycopg.connect(url) as connection:
        types = dict(connection.execute(COLUMN_TYPES, (schema,)).fetchall())
        first = connection.execute(FIRST_IN_KEY, (f"{schema}.fact_sales",)).fetchone()
        plan = connection.execute(f"EXPLAIN (VERBOSE) SELECT SUM(salesamount) FROM {schema}.factsales "
                                  "WHERE orderdate BETWEEN '2013-01-01' AND '2013-01-31'").fetchall()
    assert first == ("order_date",)
    assert (types["order_date"], types["product_key"]) == ("text", "integer")        # as the app reads them
    assert "to_char" not in str(plan).lower()


def test_the_same_question_on_the_same_version_is_read_once(shop, monkeypatch):
    _, names = shop
    asked, really = [], warehouse._fetch
    monkeypatch.setattr(warehouse, "_fetch", lambda sql: asked.append(sql) or really(sql))
    first = run_query(names, "SELECT SUM(OrderQuantity) FROM FactSales").rows
    first[0][0] = -1                                     # a caller may change what it got
    again = run_query(names, "SELECT SUM(OrderQuantity) FROM FactSales").rows
    run_query(names, "SELECT MAX(OrderQuantity) FROM FactSales")
    assert len(asked) == 2 and again != first


def test_a_kept_answer_grows_old_and_the_store_stays_small(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(warehouse.time, "monotonic", lambda: clock[0])
    answers = warehouse.Answers(size=2, seconds=60)
    for number in range(3):
        answers.put(f"q{number}", [(number,)])
    assert (answers.get("q0"), answers.get("q2")) == (None, [(2,)])
    clock[0] = 61.0
    assert answers.get("q2") is None


def test_a_dead_connection_is_replaced(shop, url):
    _, names = shop
    sql = "SELECT COUNT(*) FROM FactSales"
    first = run_query(names, sql).rows
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                      "WHERE datname = current_database() AND pid <> pg_backend_pid()")
    warehouse.ANSWERS.clear()
    assert run_query(names, sql).rows == first


def test_without_a_warehouse_the_question_fails_and_no_number_is_made_up(shop, monkeypatch):
    monkeypatch.delenv("SALES_WAREHOUSE_URL")
    with pytest.raises(warehouse.WarehouseUnavailable):
        run_query(shop[1], "SELECT COUNT(*) FROM FactSales")


def test_a_past_case_finds_its_channel_though_the_names_file_has_no_sales_row(shop, monkeypatch):
    _, names = shop
    monkeypatch.setattr(choose, "allowed", lambda scope, db: ["channel", "colour"])
    investigation = SimpleNamespace(scope=None, db=names)
    assert choose._is_a_part(investigation, "channel", "Internet")
    assert not choose._is_a_part(investigation, "channel", "Atlantis")
    assert not choose._is_a_part(investigation, "channel", "Internet'; DROP TABLE DimProduct; --")
    assert choose._is_a_part(investigation, "colour", "Red")
