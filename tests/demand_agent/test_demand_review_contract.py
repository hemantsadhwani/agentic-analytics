"""The two copies of the A2A contract agree (ADR-0036).

The sales assistant never imports ``demand_agent``; it keeps its own copy of the typed parts in
``agentic_reporting/core/demand_review/contract.py``. This test may import both, and fails the
moment one side changes a shape, a type, a limit or a docstring the other does not.
"""

from __future__ import annotations

import pytest

from agentic_reporting.core.demand_review import contract as ours

theirs = pytest.importorskip("demand_agent.contracts")

PAIRS = ["ReviewRequest", "ReviewVerdict", "PlannerDecision", "Refusal"]


@pytest.mark.parametrize("name", PAIRS)
def test_each_shape_has_the_same_json_schema(name: str) -> None:
    for mode in ("validation", "serialization"):
        assert getattr(ours, name).model_json_schema(mode=mode) == \
            getattr(theirs, name).model_json_schema(mode=mode), (name, mode)


def test_the_constants_agree() -> None:
    for c in ("CONTRACT_VERSION", "SKILL_ID", "PLANNER_GROUP", "SCOPE_REQUEST", "SCOPE_READ",
              "SCOPE_SIGN", "USER_TOKEN_HEADER", "PERIOD", "TRACE"):
        assert getattr(ours, c) == getattr(theirs, c), c


def test_a_request_we_build_is_one_the_agent_accepts_unchanged() -> None:
    mine = ours.ReviewRequest(series_id="Bikes|Northwest", period="2013-06", trace_id="abcd1234efgh",
                              investigation_id="inv-20261216T005257Z-de344010")
    assert theirs.ReviewRequest.model_validate(mine.model_dump()).model_dump() == mine.model_dump()


# --- the wire's key names (camelCase, A2A specification 5.5) ----------------------------------------

def _field_names(model: type) -> set[str]:
    out: set[str] = set()
    for name, field in model.model_fields.items():
        out.add(name)
        for arg in (field.annotation, *getattr(field.annotation, "__args__", ())):
            if isinstance(arg, type) and hasattr(arg, "model_fields"):
                out |= _field_names(arg)
    return out


@pytest.mark.parametrize("name", PAIRS)
def test_every_field_name_survives_the_trip_to_the_wire_and_back(name: str) -> None:
    for side in (ours, theirs):
        for field in _field_names(getattr(side, name)):
            wire = next(iter(side.to_wire({field: 1})))
            assert "_" not in wire, (field, wire)
            assert side.from_wire({wire: 1}) == {field: 1}, (field, wire)


def test_both_sides_convert_the_same_way_and_leave_values_alone() -> None:
    part = {"series_id": "Bikes|Northwest", "forecast_p50": 11505, "p10": 1, "note_source": "code",
            "verdict": "re_evaluate", "models": [{"model_name": "seasonal_naive", "wape_pct": 9.8}],
            "sign_off": None}
    wire = ours.to_wire(part)
    assert wire == theirs.to_wire(part) == {
        "seriesId": "Bikes|Northwest", "forecastP50": 11505, "p10": 1, "noteSource": "code",
        "verdict": "re_evaluate", "models": [{"modelName": "seasonal_naive", "wapePct": 9.8}],
        "signOff": None}
    assert ours.from_wire(wire) == theirs.from_wire(wire) == part


def test_one_field_under_two_spellings_is_refused() -> None:
    for side in (ours, theirs):
        with pytest.raises(ValueError, match="twice"):
            side.from_wire({"seriesId": "total", "series_id": "Bikes"})
