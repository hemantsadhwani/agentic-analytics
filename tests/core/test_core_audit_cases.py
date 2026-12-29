"""The audit rows about cases (core/audit.py): the first decision is kept, report rows are untouched."""

from __future__ import annotations

from dataclasses import replace

from agentic_reporting.core import audit
from agentic_reporting.core.store.memory import MemoryStore

ROW = audit.CaseRow(case="C-1", title="Bikes", at="2026-12-29T09:30:00+00:00", by="u:asha", who="Asha",
                    decision="approve")


def test_the_first_decision_about_a_case_is_the_one_that_is_kept() -> None:
    store = MemoryStore()
    assert audit.record_case(store, "org", ROW) == ROW
    late = replace(ROW, by="u:ravi", decision="reject", at="2026-12-29T09:31:00+00:00")
    assert audit.record_case(store, "org", late) == ROW
    assert audit.recent_cases(store, "org") == [ROW]


def test_an_outcome_is_a_second_row_and_comes_first_in_the_list() -> None:
    store = MemoryStore()
    outcome = replace(ROW, decision="outcome", reason="cause_confirmed", at="2026-12-30T09:30:00+00:00")
    for row in (ROW, outcome):
        audit.record_case(store, "org", row)
    assert audit.recent_cases(store, "org") == [outcome, ROW]
    assert audit.find_case(store, "org", "C-1", "outcome") == outcome


def test_rows_of_one_owner_are_not_seen_by_another_and_are_no_report_rows() -> None:
    store = MemoryStore()
    audit.record_case(store, "u:asha", ROW)
    assert audit.recent_cases(store, "org") == [] == audit.recent(store)
