"""The one feedback record: it survives the file, and it refuses what it does not know."""

from __future__ import annotations

import json
from typing import Any, get_args

import pytest

from agentic_reporting.agents.report.approval import REASON_CODES
from agentic_reporting.core.feedback_record import REASONS, Feedback, Signal, from_json_line
from agentic_reporting.workflows.tower import records

EDIT: dict[str, Any] = {
    "id": "f-20261229-0001", "at": "2026-12-29T20:30:00Z", "signal": "edit", "reason": "wrong_emphasis",
    "subject": {"kind": "case", "id": "C-0412"}, "agent": "action", "trace_id": "abcd1234efgh",
    "release": "release-abc1234", "prompt": {"name": "ticket", "hash": "9f2c0a1b"},
    "model": "google.gemma-3-12b-it", "by": "u:ana"}


def a_record(**changes: Any) -> Feedback:
    return Feedback.model_validate({**EDIT, **changes})


def test_a_record_survives_its_line_in_the_file() -> None:
    line = a_record().to_json_line()
    assert "\n" not in line
    assert json.loads(line) == EDIT
    assert from_json_line(line) == a_record()


def test_every_signal_has_its_list_of_reasons() -> None:
    assert set(REASONS) == set(get_args(Signal))


@pytest.mark.parametrize(("signal", "reason"), [(s, r) for s, reasons in REASONS.items() for r in reasons])
def test_each_known_reason_is_taken(signal: str, reason: str) -> None:
    assert a_record(signal=signal, reason=reason).reason == reason


@pytest.mark.parametrize("changes", [
    {"signal": "applause", "reason": None},
    {"reason": "I did not like it"},
    {"signal": "thumb_down", "reason": "wording"},          # a reason of another signal
    {"signal": "edit", "reason": None},
    {"signal": "outcome", "reason": None},
    {"signal": "dismiss", "reason": None},
])
def test_an_unknown_or_missing_reason_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="signal|reason"):
        a_record(**changes)


@pytest.mark.parametrize("signal", ["approve", "reject", "thumb_up", "thumb_down", "correction"])
def test_a_plain_signal_needs_no_reason(signal: str) -> None:
    assert a_record(signal=signal, reason=None).reason is None


TYPED = "why did my sales fall?"


@pytest.mark.parametrize("changes", [
    {"comment": TYPED}, {"id": TYPED}, {"agent": TYPED}, {"trace_id": TYPED}, {"release": TYPED},
    {"model": TYPED}, {"by": TYPED}, {"subject": {"kind": "case", "id": TYPED}},
    {"subject": {"kind": TYPED, "id": "C-1"}}, {"prompt": {"name": TYPED, "hash": "9f2c0a1b"}},
    {"prompt": {"name": "ticket", "hash": TYPED}},
])
def test_no_field_takes_what_a_visitor_typed(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        a_record(**changes)


def test_a_signal_about_code_names_no_agent_prompt_or_model() -> None:
    record = a_record(signal="dismiss", reason="not_a_real_change", agent=None, prompt=None, model=None)
    assert from_json_line(record.to_json_line()) == record


@pytest.mark.parametrize("by", ["u:ana", "system:tower", "visitor"])
def test_the_giver_is_a_person_a_part_of_the_product_or_a_visitor(by: str) -> None:
    assert a_record(by=by).by == by


def test_the_copied_lists_match_their_source() -> None:
    assert REASONS["edit"] == REASON_CODES
    assert REASONS["outcome"] == get_args(records.Outcome)
