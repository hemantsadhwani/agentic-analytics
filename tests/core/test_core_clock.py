"""core/clock.py: the time now as text, and months counted forward and back."""

from datetime import UTC, datetime

import pytest

from agentic_reporting.core.clock import add_months, iso_at, iso_now


def test_now_is_utc_to_the_second() -> None:
    now = datetime.fromisoformat(iso_now())
    assert now.utcoffset() == UTC.utcoffset(None)
    assert now.microsecond == 0
    assert abs((datetime.now(UTC) - now).total_seconds()) < 5


def test_a_moment_is_written_in_utc_to_the_second() -> None:
    assert iso_at(1_800_000_000.9) == "2027-01-15T08:00:00+00:00"


@pytest.mark.parametrize("month, count, expected", [
    ("2013-11", 1, "2013-12"), ("2013-12", 1, "2014-01"), ("2013-01", -1, "2012-12"),
    ("2013-05", -12, "2012-05"), ("2013-05", 0, "2013-05")])
def test_months_are_counted_across_the_year_end(month: str, count: int, expected: str) -> None:
    assert add_months(month, count) == expected
