"""The correction detector: "no, I meant ..." and nothing else (kept from the learning loop, ADR-0046)."""

from __future__ import annotations

import pytest

from agentic_reporting.agents.sales_chat.corrections import is_correction


@pytest.mark.parametrize("message", [
    "No, I meant total gross margin", "no - total gross margin", "Wrong, show me gross margin",
    "I meant gross margin", "not that, the margin", "That's wrong", "no that is not it",
])
def test_a_person_who_corrects_is_heard(message):
    assert is_correction(message)


@pytest.mark.parametrize("message", [
    "No discount this time, what were total sales in Germany in 2012?", "What were total sales?",
    "Show November by month", "Nothing else, thanks",
])
def test_an_ordinary_message_is_no_correction(message):
    assert not is_correction(message)
