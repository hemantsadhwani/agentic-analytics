"""The investigation's pointer to a forecast review (``review_target``, ADR-0036).

It appears only when the demand-review feature is on in this process, and only on a forecast
finding whose actual fell outside the band. Off, the investigation's JSON is the same as before
the field existed: the key is left out of every dump, not sent as null. It never changes a
line, a number or a check. Runs the real investigation offline (fake models, the fixture
forecast store plus June 2013's backtest row, as ``test_investigate_fallback.py`` does).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from investigate_helpers import (
    AW,
    DEC,
    JUNE,
    STANDARD_TASKS,
    RoleFake,
    ask,
    cuts,
    documents,
    drills,
    follow,
    investigator,
    plan,
    rag,
    summary,
)

from agentic_reporting.blocks import Finding, blocks_from_answer, blocks_from_investigation
from agentic_reporting.investigate.wire import WireFinding, WireInvestigation

pytest.importorskip("mcp")
pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

ON = {"DEMAND_ENABLED": "1", "DEMAND_AGENT_URL": "https://agent.example",
      "DEMAND_TOKEN_URL": "https://auth.example/oauth2/token", "DEMAND_CLIENT_ID": "c",
      "DEMAND_CLIENT_SECRET": "s", "DEMAND_RESOURCE": "r"}
SUMMARY = "Reseller accounts for 111.8% of the fall, while Internet moved the other way."


@pytest.fixture(scope="module")
def june_store(tmp_path_factory) -> str:
    """The fixture store plus June 2013's backtest row for the total (outside its band)."""
    from forecasting.fixture_store import build_store
    path = build_store(tmp_path_factory.mktemp("fc") / "forecast_store.sqlite")
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("INSERT INTO forecast_history (series_id, period, step, cutoff, p10, p50, "
                     "p90, actual) VALUES ('total', '2013-06', 1, '2013-05', 10784, 11505, "
                     "20197, 9662)")
    conn.close()
    return str(Path(path))


def run(question: str, store: str):
    p = RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                 DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(SUMMARY)] * 2)
    docs = documents(RoleFake(RagAnswer=[rag(), rag(), rag()]))
    return ask(question, investigator(p, docs=docs, forecasts=store))


def forecast_of(a) -> dict:
    return next(f for f in a.investigation["findings"] if f["agent"] == "forecast")


def strip_volatile(d: dict) -> dict:
    d = json.loads(json.dumps(d))
    for k in ("id", "ms", "cost_usd"):
        d.pop(k, None)
    for t in d.get("tasks", []):
        t.pop("ms", None)
    return d


def test_off_the_key_is_absent_on_and_outside_the_band_it_names_the_series_and_month(
        june_store, monkeypatch) -> None:
    for k in ON:
        monkeypatch.delenv(k, raising=False)
    off = run(JUNE, june_store)
    f_off = forecast_of(off)
    assert "review_target" not in f_off
    assert "review_target" not in json.dumps(off.investigation)

    for k, v in ON.items():
        monkeypatch.setenv(k, v)
    on = run(JUNE, june_store)
    f_on = forecast_of(on)
    assert f_on["review_target"] == {"series_id": "total", "periods": ["2013-06"]}
    # nothing else about the finding changed: same lines, table, check, note
    assert {k: v for k, v in f_on.items() if k != "review_target"} == f_off
    assert on.text == off.text and on.check == off.check
    for f in on.investigation["findings"]:
        if f["agent"] != "forecast":
            assert "review_target" not in f
    # the page gets it on the Finding block, and only there
    state = blocks_from_answer(json.loads(json.dumps(on.to_dict())))
    found = [b for b in state.blocks if isinstance(b, Finding)]
    assert [b.review_target.model_dump() for b in found if b.review_target] == [
        {"series_id": "total", "periods": ["2013-06"]}]
    snap = blocks_from_investigation(on.investigation).model_dump()
    targets = [b.get("review_target") for b in snap["blocks"] if b.get("type") == "finding"]
    assert [t for t in targets if t] == [{"series_id": "total", "periods": ["2013-06"]}]
    off_snap = blocks_from_investigation(off.investigation).model_dump()
    assert all("review_target" not in b for b in off_snap["blocks"])


def test_on_but_not_outside_the_band_there_is_no_target(june_store, monkeypatch) -> None:
    for k, v in ON.items():
        monkeypatch.setenv(k, v)
    dec = run(DEC, june_store)                     # December: not comparable (a data gap)
    assert "review_target" not in forecast_of(dec)


def test_switched_on_without_its_settings_is_off(june_store, monkeypatch) -> None:
    monkeypatch.setenv("DEMAND_ENABLED", "1")
    for k in ON:
        if k != "DEMAND_ENABLED":
            monkeypatch.delenv(k, raising=False)
    assert "review_target" not in forecast_of(run(JUNE, june_store))


def test_old_snapshots_and_dumps_still_validate() -> None:
    """A dump written before the field existed validates; a finding without it dumps the same
    keys as before."""
    old = {"task_id": "t3", "agent": "forecast", "title": "Forecast against actual (total)",
           "status": "ok", "lines": [], "table": None, "sources": [], "queries": [],
           "checked": None, "note": ""}
    w = WireFinding.model_validate(old)
    assert w.model_dump() == old
    inv = WireInvestigation(id="inv-1", status="done", question="q", findings=[w])
    assert "review_target" not in json.dumps(inv.model_dump())
    with pytest.raises(ValueError):
        WireFinding.model_validate({**old, "review_target": {"series_id": "total", "periods": []}})
    with pytest.raises(ValueError):
        WireFinding.model_validate({**old, "review_target": {"series_id": "total",
                                                             "periods": ["a", "b", "c", "d"]}})
