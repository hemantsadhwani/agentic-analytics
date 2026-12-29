"""A remote task as the page sees it (agentic_reporting/core/demand_review/views.py), by code.

Every state; the viewer's flags (who asked, who may sign and why not); user ids never in the
view; a malformed, oversized or off-topic part shown as "not understood", never guessed at;
the status text cut to 200 characters; only typed data parts read.
"""

from __future__ import annotations

import copy
import json

import pytest
from test_demand_review_fake import STATE, VERDICT, floats

from agentic_reporting.core.demand_review.views import (
    AgentInfo,
    Link,
    ReviewView,
    Viewer,
    for_viewer,
    view_from_task,
)

INFO = AgentInfo(name="demand-planning-agent", card_url="https://agent.example/.well-known/agent-card.json",
                 task_id="")
ASHA, RAVI, MEENA = "sub-asha-1", "sub-ravi-2", "sub-meena-3"
TID = "0d38c915-fc91-4938-a58b-358f447d783e"


def task(state: str, *, text: str | None = None, data: dict | None = None,
         verdict: dict | None = None, requested_by: str = ASHA) -> dict:
    status: dict = {"state": STATE.get(state, state), "timestamp": "2026-12-17T09:30:00.123456Z"}
    parts = ([{"text": text}] if text is not None else []) + ([{"data": floats(data)}] if data else [])
    if parts:
        status["message"] = {"messageId": "m", "role": "ROLE_AGENT", "parts": parts}
    t = {"id": TID, "contextId": "c", "status": status,
         "metadata": {"traceId": "x" * 12, "seriesId": "total", "period": "2013-06",
                      "requestedBy": requested_by, "caller_authorization": "Bearer leaked"}}
    if verdict is not None:
        t["artifacts"] = [{"artifactId": "forecast-review", "name": "forecast-review",
                           "parts": [{"data": floats(verdict)}]}]
    return t


NOBODY = Viewer()


def build(t: dict, viewer: Viewer = NOBODY) -> ReviewView:
    base, who = view_from_task(t, Link(t["id"], "total", "2013-06", "trace1234abcd"),
                               agent=INFO, now=1_800_000_000.0)
    return for_viewer(base, who, viewer)


SIGNED = {"decision": "approve", "by": RAVI, "comment": "Agreed: watch July.", "at": "2026-12-17T10:02:00Z"}


@pytest.mark.parametrize(("state", "want"), [
    ("submitted", "submitted"), ("working", "working"), ("input_required", "input_required"),
    ("completed", "completed"), ("rejected", "rejected"), ("failed", "failed"),
    ("canceled", "canceled"), ("TASK_STATE_AUTH_REQUIRED", "unknown"), ("weird", "unknown")])
def test_every_state(state: str, want: str) -> None:
    v = build(task(state))
    assert v.state == want and v.id == TID and v.agent.task_id == TID
    assert (v.agent.protocol, v.agent.binding) == ("A2A 1.0", "HTTP+JSON")
    assert v.series_id == "total" and v.period == "2013-06" and v.trace_id == "trace1234abcd"
    assert v.updated_at == "2026-12-17T09:30:00Z"


def test_working_shows_the_agents_status_line() -> None:
    v = build(task("working", text="Re-testing model 3 of 8: auto_ets"))
    assert v.status_text == "Re-testing model 3 of 8: auto_ets" and v.verdict is None


def test_the_status_text_is_cut_to_200_characters() -> None:
    v = build(task("working", text="word " * 100))
    assert len(v.status_text) == 200 and v.status_text.endswith("…")


def test_waiting_has_the_verdict_without_the_requester() -> None:
    v = build(task("input_required", text="Waiting.", verdict=VERDICT(TID, ASHA)))
    assert v.verdict is not None and v.verdict.verdict == "watch"
    assert v.verdict.record.forecast_p50 == 11505 and v.verdict.record.actual == 9662
    assert v.verdict.champion == "auto_arima" and len(v.verdict.models) == 8
    assert v.verdict.models[0].is_champion
    dumped = v.model_dump()
    assert "requested_by" not in dumped["verdict"] and v.sign_off is None


def test_completed_has_the_sign_off_without_the_signer() -> None:
    v = build(task("completed", verdict=VERDICT(TID, ASHA, sign_off=SIGNED)), Viewer(RAVI, True))
    assert v.sign_off is not None and v.sign_off.decision == "approve" and v.sign_off.by_you
    assert v.verdict.sign_off.model_dump() == {"decision": "approve", "comment": "Agreed: watch July.",
                                               "at": "2026-12-17T10:02:00Z"}
    other = build(task("completed", verdict=VERDICT(TID, ASHA, sign_off=SIGNED)), Viewer(MEENA, True))
    assert other.sign_off.by_you is False


@pytest.mark.parametrize("viewer", [Viewer(), Viewer(ASHA), Viewer(RAVI, True), Viewer(MEENA)])
def test_user_ids_never_reach_the_view(viewer: Viewer) -> None:
    v = build(task("completed", verdict=VERDICT(TID, ASHA, sign_off=SIGNED)), viewer)
    text = json.dumps(v.model_dump(mode="json"))
    assert ASHA not in text and RAVI not in text and "leaked" not in text


@pytest.mark.parametrize(("viewer", "can", "block", "mine"), [
    (Viewer(), False, "sign_in", False),
    (Viewer(MEENA, planner=False), False, "not_a_planner", False),
    (Viewer(ASHA, planner=True), False, "four_eyes", True),
    (Viewer(ASHA, planner=False), False, "not_a_planner", True),
    (Viewer(RAVI, planner=True), True, "", False),
])
def test_who_may_sign_while_it_waits(viewer: Viewer, can: bool, block: str, mine: bool) -> None:
    v = build(task("input_required", verdict=VERDICT(TID, ASHA)), viewer)
    assert (v.can_sign, v.sign_block, v.requested_by_you) == (can, block, mine)


def test_nobody_signs_outside_input_required() -> None:
    for state in ("submitted", "working", "completed", "rejected"):
        v = build(task(state), Viewer(RAVI, True))
        assert (v.can_sign, v.sign_block) == (False, "")


def test_requested_by_you_is_known_before_the_verdict_from_the_metadata() -> None:
    assert build(task("working"), Viewer(ASHA)).requested_by_you is True
    assert build(task("working"), Viewer(RAVI)).requested_by_you is False
    assert build(task("working"), Viewer()).requested_by_you is False


def test_a_refusal_is_read_from_the_status_message_or_an_artifact() -> None:
    r = {"kind": "forecast_review_refusal", "version": 1, "code": "inside_band",
         "message": "The actual fell inside the band.", "review_id": None}
    v = build(task("rejected", data=r))
    assert v.refusal.model_dump() == {"code": "inside_band", "message": "The actual fell inside the band."}
    t = task("rejected")
    t["artifacts"] = [{"artifactId": "x", "name": "refusal", "parts": [{"data": floats(r)}]}]
    assert build(t).refusal.code == "inside_band"


@pytest.mark.parametrize("break_it", [
    lambda v: v.update(extra_field=1),                          # an unknown field
    lambda v: v.update(verdict="sell"),                         # not a verdict word
    lambda v: v["record"].pop("actual"),                        # a missing field
    lambda v: v.update(reasons=["x" * 40_000]),                 # far too big
    lambda v: v.update(series_id="Bikes"),                      # about something we did not ask
])
def test_a_bad_verdict_is_not_understood_and_nothing_of_it_is_shown(break_it) -> None:
    bad = copy.deepcopy(VERDICT(TID, ASHA))
    break_it(bad)
    v = build(task("input_required", text="Waiting.", verdict=bad), Viewer(RAVI, True))
    assert v.not_understood is True and v.verdict is None and v.can_sign is False
    assert v.state == "input_required"


def test_two_data_parts_in_the_verdict_artifact_are_not_understood() -> None:
    t = task("input_required", verdict=VERDICT(TID, ASHA))
    t["artifacts"][0]["parts"].append({"data": {"kind": "forecast_review"}})
    assert build(t).not_understood is True


def test_a_bad_refusal_is_not_understood() -> None:
    v = build(task("rejected", data={"kind": "forecast_review_refusal", "code": "because"}))
    assert v.refusal is None and v.not_understood is True


def test_text_parts_are_never_read_as_data() -> None:
    t = task("input_required", text=json.dumps(VERDICT(TID, ASHA)))
    v = build(t)
    assert v.verdict is None and v.not_understood is False
    assert len(v.status_text) == 200
