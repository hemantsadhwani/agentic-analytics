"""Shared by test_session, test_followup, test_memory, test_preferences.

The database is ``samples/adventureworks.sqlite`` when it is built, else the tiny
AdventureWorks-shaped database of ``test_chat.py`` (set ``SESSION_TESTS_TINY=1`` to force
the tiny one). Tests use only names both have: the regions Canada, France and Northwest, the
products "Mountain-200 Black, 38" and "Road-150 Red, 44", the colours Black and Red. Tests
that need more of the real vocabulary are marked ``needs_aw``.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from test_chat import SCHEMA

from agentic_reporting.agents.sales_chat.session import Deps, Limits
from agentic_reporting.core.providers.base import LLMResponse
from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider, question_key
from agentic_reporting.core.ratelimit import MemoryRateLimiter
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.data.query import run_query

AW = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
USE_AW = AW.is_file() and not os.environ.get("SESSION_TESTS_TINY")
needs_aw = pytest.mark.skipif(not USE_AW, reason="needs samples/adventureworks.sqlite "
                              "(python samples/load_adventureworks.py)")


def make_db(tmp_path: Path) -> Path:
    if USE_AW:
        return AW
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return db


def internet_sql(where: str, start: str, end: str) -> str:
    """Internet sales, the way the reference SQL is written (aliases, literal values). Only
    the tables the filter needs are joined: the guard refuses a table the question did not link."""
    joins = ("JOIN DimSalesTerritory t ON f.SalesTerritoryKey = t.SalesTerritoryKey "
             if "t." in where else "") + (
        "JOIN DimProduct p ON f.ProductKey = p.ProductKey " if "p." in where else "")
    cond = f"{where} AND " if where else ""
    return ("SELECT ROUND(SUM(f.SalesAmount), 2) AS internet_sales FROM FactInternetSales f "
            f"{joins}WHERE {cond}f.OrderDate BETWEEN '{start}' AND '{end}'")


def region(name: str) -> str:
    return f"t.SalesTerritoryRegion = '{name}'"


# The questions the tests ask, with their hand-written SQL (the offline fake answers these).
Q_CANADA = "What were internet sales in Canada in 2013?"
BOOK: dict[str, str] = {
    Q_CANADA: internet_sql(region("Canada"), "2013-01-01", "2013-12-31"),
    "What were internet sales in France in 2013?": internet_sql(region("France"), "2013-01-01",
                                                                "2013-12-31"),
    "What were internet sales in Canada in 2014?": internet_sql(region("Canada"), "2014-01-01",
                                                                "2014-12-31"),
    "What were internet sales in 2013, for Canada?": internet_sql(region("Canada"), "2013-01-01",
                                                                  "2013-12-31"),
    "What were internet sales in 2013?": internet_sql("", "2013-01-01", "2013-12-31"),
    "What were internet sales of Mountain-200 Black, 38 in 2013?": internet_sql(
        "p.EnglishProductName = 'Mountain-200 Black, 38'", "2013-01-01", "2013-12-31"),
}


def rows_of(question: str, db: Path) -> list[list[Any]]:
    return run_query(db, BOOK[question]).rows


class CostlySQL(FakeSQLProvider):
    """The fake SQL writer, but each call costs ``usd`` (for the daily dollar limit)."""

    def __init__(self, usd: float, **kw: Any) -> None:
        super().__init__(**kw)
        self.usd = usd

    def complete(self, **kw: Any) -> LLMResponse:
        r = super().complete(**kw)
        r.cost_usd = self.usd
        return r


def make_deps(db: Path, store: Any = None, sql: Any = None, **kw: Any) -> Deps:
    book = {question_key(q): (s, ["internet_sales"]) for q, s in BOOK.items()}
    return Deps(db, sql or FakeSQLProvider(extra=book), FactsFakeProvider(),
                store if store is not None else MemoryStore(), MemoryRateLimiter(),
                limits=kw.pop("limits", Limits(20, 200, 0.5)), **kw)


def book_sql(usd: float = 0.0) -> FakeSQLProvider:
    book = {question_key(q): (s, ["internet_sales"]) for q, s in BOOK.items()}
    return CostlySQL(usd, extra=book) if usd else FakeSQLProvider(extra=book)
