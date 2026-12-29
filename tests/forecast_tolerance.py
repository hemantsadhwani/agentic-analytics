"""How the tower's tests compare a forecast: close, not exact.

The forecast store is made by the real models when the tests run. Their arithmetic differs a little from one
platform to another: Linux gives 12,247 units where Windows gives 12,236, about 0.1%. So a forecast, and the
two ends of its range, may be 1% away from the kept number, or one whole unit for a small series. A percent
worked out from a forecast may be one point away. Everything else is compared exactly: the series, the month,
the order, the actual sales and every other word.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

TOLERANCE = 0.01
# Where the tower's sentences hold a number that comes from a forecast.
FROM_A_FORECAST = re.compile(r"(?<=\(middle )[\d,]+(?=\))"                 # "(middle 11,505)"
                             r"|(?<=\d{4}: )[\d,]+(?=; actual )"           # "in June 2013: 11,505; actual 9,662"
                             r"|\b\d+(?=% (?:under|over) forecast)")       # "sold 16% under forecast"


def near(forecast: float) -> Any:
    """Equal to every number a platform may give for ``forecast``."""
    return pytest.approx(forecast, rel=TOLERANCE, abs=1)


def split(text: str) -> tuple[list[str], list[int]]:
    """The lines of ``text`` with each forecast number left out, and those numbers in their order."""
    numbers = [int(number.replace(",", "")) for number in FROM_A_FORECAST.findall(text)]
    return FROM_A_FORECAST.sub("(forecast)", text).splitlines(), numbers


def assert_same_words(said: str, kept: str) -> None:
    """``said`` is ``kept`` word for word; only its forecast numbers may be a little away."""
    words, numbers = split(said)
    kept_words, kept_numbers = split(kept)
    assert words == kept_words
    assert numbers == [near(number) for number in kept_numbers]
