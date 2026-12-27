"""The eval of long investigations (ADR-0049), offline: development questions only, and it stops at
its dollar cap."""

from __future__ import annotations

from typing import Any

import pytest
from investigate_helpers import AW

from eval import long_investigation_eval as eval_long

pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


def test_no_question_is_held_out() -> None:
    held_out = {case["question"] for case in eval_long.load_golden(eval_long.GOLDEN)["cases"]
                if case["split"].startswith("heldout")}
    asked = eval_long.questions()
    assert len(asked) == len(eval_long.CASES) + 2
    assert held_out and not held_out & {case["question"] for case in asked}


def test_two_jobs_end_although_a_worker_dies_and_the_second_finds_the_first() -> None:
    site = eval_long.build(fake=True)
    both = eval_long.questions(["x01", "x01-again"])
    rows, stopped = eval_long.run_all(site, both, 1.0, False, lambda line: None)
    assert [row["status"] for row in rows] == ["approved"] * 2 and stopped == ""
    assert all(row["worker_died"] and row["repeat_usd"] == 0 and row["case_saved"] for row in rows)
    assert [len(row["similar"]) for row in rows] == [0, 1]


def test_it_stops_before_the_cap() -> None:
    site: Any = eval_long.build(fake=True)
    site.spent.append(0.50)
    rows, stopped = eval_long.run_all(site, eval_long.questions(["x01"]), 0.55, False, lambda line: None)
    assert rows == [] and stopped.startswith("stopped before x01")
