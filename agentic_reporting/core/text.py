"""Small text helpers that several parts of the product share."""

from __future__ import annotations


def join_with_and(items: list[str]) -> str:
    """The items as one phrase: "Bikes, Helmets and Socks"."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def quote_identifier(name: str) -> str:
    """A table or column name in double quotes, safe to write into SQL."""
    return '"' + name.replace('"', '""') + '"'
