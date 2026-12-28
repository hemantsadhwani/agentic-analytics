"""Values far from history: a price ten times higher, a market that doubles in one day.

History is every good sales row of the files that arrived earlier, as those files stand now: without
the withdrawn ones and with the corrections a person accepted. The same files and decisions always
judge a row the same way. The first file has no history; its prices are judged against the products'
list prices.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Any

from sales_pipeline.clean import BadRow, Row
from sales_pipeline.contract import Limits

Market = tuple[str, Any]            # channel and territory


class SalesHistory:
    """What earlier files said about prices and about each market's days."""

    def __init__(self, limits: Limits, products: list[Row]) -> None:
        self.limits = limits
        self.list_prices = {p["product_key"]: p["list_price"] for p in products if p["list_price"]}
        self.prices: dict[Any, list[Decimal]] = defaultdict(list)
        self.market_days: dict[Market, dict[date, Decimal]] = defaultdict(dict)
        self._usual: dict[Any, Decimal | None] = {}         # worked out once, until the history changes

    def add(self, rows: list[Row]) -> None:
        """Take in the good rows of one file."""
        self._usual.clear()
        for row in rows:
            self.prices[row["product_key"]].append(row["unit_price"])
        for (market, day), total in _day_totals(rows).items():
            days = self.market_days[market]
            days[day] = days.get(day, Decimal(0)) + total

    def forget(self, rows: list[Row]) -> None:
        """Take out rows that an accepted correction replaced."""
        self._usual.clear()
        for row in rows:
            self.prices[row["product_key"]].remove(row["unit_price"])
        for (market, day), total in _day_totals(rows).items():
            self.market_days[market][day] -= total

    def odd_rows(self, rows: list[Row]) -> dict[int, BadRow]:
        """The rows of one new file that must wait: position in ``rows`` -> why."""
        odd = self._odd_prices(rows)
        good = [row for position, row in enumerate(rows) if position not in odd]
        odd_days = self._odd_days(good)
        for position, row in enumerate(rows):
            detail = odd_days.get((_market(row), row["order_date"]))
            if detail and position not in odd:
                odd[position] = BadRow("odd_market_day", detail)
        return odd

    def odd_price(self, row: Row) -> str:
        """Why the price of one row is odd; empty when it is not."""
        product = row["product_key"]
        if product not in self._usual:
            self._usual[product] = self._usual_price(product)
        return self._price_problem(row, self._usual[product])

    def _odd_prices(self, rows: list[Row]) -> dict[int, BadRow]:
        odd = {}
        for position, row in enumerate(rows):
            if detail := self.odd_price(row):
                odd[position] = BadRow("odd_price", detail)
        return odd

    def _usual_price(self, product: Any) -> Decimal | None:
        earlier = self.prices.get(product)
        return median(earlier) if earlier else self.list_prices.get(product)

    def _price_problem(self, row: Row, usual: Decimal | None) -> str:
        """Both prices of a line are judged: the stated one and money divided by units."""
        if row["order_quantity"] <= 0:
            return f"order_quantity is {row['order_quantity']}"
        if not usual:
            return ""
        times = self.limits.price_times
        paid = row["sales_amount"] / row["order_quantity"]
        for name, price in (("unit_price", row["unit_price"]), ("sales_amount for one unit", paid)):
            if price >= usual * times or price * times <= usual:
                return f"{name} {price:.4f} is far from the usual {usual:.4f} (limit: {times} times)"
        return ""

    def _odd_days(self, rows: list[Row]) -> dict[tuple[Market, date], str]:
        odd = {}
        for (market, day), new in _day_totals(rows).items():
            days = self.market_days.get(market, {})
            others = [total for other, total in days.items() if other != day]
            if len(others) < self.limits.market_history_days:
                continue
            best, total = max(others), days.get(day, Decimal(0)) + new
            if total > best * self.limits.market_day_times:
                odd[(market, day)] = (f"{market[0]} sales in territory {market[1]} on {day} are {total:.2f}; "
                                      f"the best day before was {best:.2f}")
        return odd


def _market(row: Row) -> Market:
    return (row["channel"], row["territory_key"])


def _day_totals(rows: list[Row]) -> dict[tuple[Market, date], Decimal]:
    totals: dict[tuple[Market, date], Decimal] = defaultdict(Decimal)
    for row in rows:
        totals[(_market(row), row["order_date"])] += row["sales_amount"]
    return totals
