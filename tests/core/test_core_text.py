"""core/text.py: the small text helpers that several parts of the product share."""

from agentic_reporting.core.text import join_with_and, quote_identifier


def test_one_item_stands_alone() -> None:
    assert join_with_and(["Bikes"]) == "Bikes"


def test_the_last_two_items_are_joined_by_and() -> None:
    assert join_with_and(["Bikes", "Helmets"]) == "Bikes and Helmets"
    assert join_with_and(["Bikes", "Helmets", "Socks"]) == "Bikes, Helmets and Socks"


def test_a_name_is_quoted_for_sql_and_its_own_quotes_are_doubled() -> None:
    assert quote_identifier("DimProduct") == '"DimProduct"'
    assert quote_identifier('odd"name') == '"odd""name"'
