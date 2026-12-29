"""The tower's offline eval: it passes on the golden file, and it notices a case that ends elsewhere."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from forecast_tolerance import assert_same_words

pytest.importorskip("a2a")
pytest.importorskip("jwt")

from eval import tower_eval, tower_run_record  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.tower_world import TowerWorld  # noqa: E402

GOLDEN: dict[str, Any] = json.loads(tower_eval.GOLDEN.read_text(encoding="utf-8"))["months"]


def check(sales: Path, month: str, golden: dict[str, Any]) -> list[str]:
    return tower_eval.check_month(month, golden, lambda: TowerWorld(sample(sales), sales))


@pytest.mark.parametrize("month", ["2013-08", "2013-09", "2013-11"])
def test_a_month_ends_as_the_golden_file_says(sales: Path, month: str) -> None:
    assert check(sales, month, GOLDEN[month]) == []


def test_the_words_of_the_pages_examples_are_what_a_run_says_today(sales: Path) -> None:
    said = tower_run_record.run(TowerWorld(sample(sales), sales))
    # They differ? Run: python -m eval.tower_run_record, then python -m eval.tower_fixtures
    assert_same_words(tower_run_record.as_text(said), tower_run_record.RECORD.read_text(encoding="utf-8"))


def test_a_forecast_may_differ_by_platform_and_nothing_else_may() -> None:
    kept = "Bikes sold 16% under forecast in June 2013. Forecast in June 2013: 11,505; actual 9,662."
    assert_same_words(kept.replace("11,505", "11,517").replace("16%", "17%"), kept)
    for wrong in (kept.replace("11,505", "11,705"), kept.replace("16%", "18%"), kept.replace("9,662", "9,663"),
                  kept.replace("under", "over"), kept.replace("Bikes", "Clothing")):
        with pytest.raises(AssertionError):
            assert_same_words(wrong, kept)


def test_another_end_is_reported(sales: Path) -> None:
    golden = copy.deepcopy(GOLDEN["2013-09"])
    golden["ends"]["Bikes|United Kingdom"] = ["keep", "no_action", ""]
    (wrong,) = check(sales, "2013-09", golden)
    assert "2013-09: expected" in wrong


def test_every_opened_case_has_an_end_in_the_golden_file() -> None:
    assert all(len(golden.get("ends", {})) == golden["opens"] for golden in GOLDEN.values())
