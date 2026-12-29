"""The forecast band's level as a fact, and the code-written answer, offline.

Dev, 15 Dec 2026 (run ``inv-20261215T175653Z-7f7c544d``, June 2013): the model's summary said
"... fell outside the 80% band the forecast expected", which was true, and the number check
rejected it ("number not in the lines: 80%"), because no line held the band's level as a
fact. The code-written answer that replaced it gave the headline and the channel line only,
so the forecast verdict was missing from the summary. Now the level comes from the
forecasting contract into the evidence and the lines, and the code-written answer carries one
line per kind of evidence: the biggest movers, the forecast verdict, what was recorded.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from investigate_helpers import (
    AW,
    DEC,
    JUNE,
    Q1,
    RESELLER_NOTE,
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

from agentic_reporting.agents.investigation import forecast_evidence
from agentic_reporting.agents.investigation.wire import WireInvestigation

pytest.importorskip("mcp")
pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

GOOD_JUNE = ("Reseller accounts for 111.8% of the fall, while Internet moved the other way. "
             "The actual total units of 9,662 fell outside the 80% band the forecast expected.")
WRONG_LEVEL = GOOD_JUNE.replace("80%", "90%")
JUNE_FORECAST = ("Forecast check: the actual 9,662 total units in June 2013 was outside the 80% "
                 "band the forecast expected (p50 11,505).")
JUNE_CHANNEL = "By channel: Reseller -5,937 (111.8% of the fall); Internet +626 (moved the other way)."


@pytest.fixture(scope="module")
def june_store(tmp_path_factory) -> str:
    """The fixture store plus June 2013's one-month-ahead backtest row for the total, with the
    values the deployed store holds (p10 10,784, p50 11,505, p90 20,197, actual 9,662)."""
    from eval.fixture_store import build_store
    path = build_store(tmp_path_factory.mktemp("fc") / "forecast_store.sqlite")
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("INSERT INTO forecast_history (series_id, period, step, cutoff, p10, p50, "
                     "p90, actual) VALUES ('total', '2013-06', 1, '2013-05', 10784, 11505, "
                     "20197, 9662)")
    conn.close()
    return str(Path(path))


def june(*summaries: str) -> RoleFake:
    return RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                    DrillPicks=[drills()], FollowUp=[follow()],
                    Summary=[summary(s) for s in summaries])


def june_answer(store: str, *summaries: str):
    docs = documents(RoleFake(RagAnswer=[rag(), rag(), rag()]))
    return ask(JUNE, investigator(june(*summaries), docs=docs, forecasts=store))


def june_record(store: str, *summaries: str):
    """The answer and its run record (the writer's attempts and what code dropped)."""
    from agentic_reporting.core.store.memory import MemoryStore
    state = MemoryStore()
    docs = documents(RoleFake(RagAnswer=[rag(), rag(), rag()]))
    a = ask(JUNE, investigator(june(*summaries), docs=docs, forecasts=store, store=state))
    return a, state.get("org", "investigation", a.investigation["id"])["writer"]


# --- Fix A: the band's level is a fact ------------------------------------------------------------

def test_the_band_level_is_read_from_the_forecasting_contract(monkeypatch) -> None:
    from forecasting import contracts as config
    assert forecast_evidence.band_level() == 80
    monkeypatch.setattr(config, "LOWER_Q", 0.05)
    monkeypatch.setattr(config, "UPPER_Q", 0.95)
    assert forecast_evidence.band_level() == 90


def test_the_forecast_lines_state_the_level_from_the_evidence(june_store: str) -> None:
    a = june_answer(june_store, GOOD_JUNE)
    w = WireInvestigation.model_validate(a.investigation)
    f = next(f for f in w.findings if f.agent == "forecast")
    assert f.lines == ["Forecast for total units in 2013-06 (p50): 11,505; actual 9,662: "
                       "outside the 80% band."]
    assert "the band is the 80% interval (p10 to p90)" in f.note


def test_a_summary_naming_the_80_percent_band_passes(june_store: str) -> None:
    """It passes the check; then code drops it, as it does every model sentence about the
    forecast, and its own forecast line says the verdict (Change 1)."""
    a, rec = june_record(june_store, GOOD_JUNE)
    assert rec["attempts"][0]["problems"] == []
    assert a.answer_mode == "model", a.check
    assert a.check["ok"] is True
    first, second = GOOD_JUNE.split(". ", 1)
    assert rec["dropped_forecast_sentences"] == [second]
    assert a.text.endswith(f"{first}. {JUNE_FORECAST}")


def test_a_summary_naming_another_level_fails(june_store: str) -> None:
    from agentic_reporting.core.store.memory import MemoryStore
    store = MemoryStore()
    docs = documents(RoleFake(RagAnswer=[rag(), rag(), rag()]))
    a = ask(JUNE, investigator(june(WRONG_LEVEL, WRONG_LEVEL), docs=docs, forecasts=june_store,
                               store=store))
    assert a.answer_mode == "code" and "90%" not in a.text
    rec = store.get("org", "investigation", a.investigation["id"])
    assert [x["problems"] for x in rec["writer"]["attempts"]] == [
        ["number not in the lines: 90%", "band level not in the lines: 90% (the lines say 80%)"]] * 2


def test_the_band_level_is_a_level_not_a_fall() -> None:
    """"fell outside the 80% band" is not a fall of 80%; "sales fell 80%" still is."""
    from agentic_reporting.agents.investigation.checker import band_level_problems
    facts = {"fc.level": 80.0}
    masked, problems = band_level_problems("Units fell outside the 80% band.", facts)
    assert problems == [] and "80" not in masked
    masked, problems = band_level_problems("Units fell 80% this month.", facts)
    assert problems == [] and "80%" in masked              # not a band: the number check reads it
    _, problems = band_level_problems("Units fell outside the 80% range.", {})
    assert problems == ["band level not in the lines: 80% (the lines say no band level)"]


def test_the_level_follows_the_config_into_the_lines(monkeypatch, june_store: str) -> None:
    """A store built with other quantiles says another level: the line and the accepted
    number move with the config, never with a prompt."""
    from forecasting import contracts as config
    monkeypatch.setattr(config, "LOWER_Q", 0.05)
    monkeypatch.setattr(config, "UPPER_Q", 0.95)
    a, rec = june_record(june_store, WRONG_LEVEL)
    assert rec["attempts"][0]["problems"] == []
    assert a.answer_mode == "model", a.check
    assert a.text.endswith(JUNE_FORECAST.replace("80%", "90%"))


# --- Fix B: the code-written answer carries the evidence that matters -----------------------------

def test_june_in_fallback_shows_the_forecast_verdict(june_store: str) -> None:
    a = june_answer(june_store, WRONG_LEVEL, WRONG_LEVEL)
    assert a.answer_mode == "code" and a.check["ok"] is True
    assert a.text == ("Total units sold fell from 14,973 in May 2013 to 9,662 in June 2013 "
                      f"(-5,311, -35.5%). {JUNE_CHANNEL} {JUNE_FORECAST}")


def test_december_in_fallback_shows_the_gap_lead_the_channel_line_and_the_data_note() -> None:
    bad = "Total sales fell by 3,322,795. Components accounts for 79.0% of the fall."
    p = RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                 DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(bad), summary(bad)])
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    assert a.answer_mode == "code" and a.check["ok"] is True
    gap = a.text.index("Data gap: December 2013 has no reseller data")
    head = a.text.index("Total sales fell from 5,197,155 in November 2013")
    channel = a.text.index("By channel: Reseller -3,416,235 (102.8% of the fall); "
                           "Internet +93,440 (moved the other way).")
    note = a.text.index("At the same time, the data note \"Reseller data ends on 29 November "
                        "2013\" was recorded.")
    assert gap < head < channel < note
    assert "Forecast check" not in a.text        # no forecast store here: nothing to say


def test_q1_in_fallback_shows_the_promotions(tmp_path) -> None:
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    bad = "Touring Bikes accounts for 99.0% of the rise."
    p = RoleFake(Plan=[plan(("sales", "Which products account for the rise?"),
                            ("documents", "What promotions ran?"))],
                 CutPicks=[cuts("product_category")],
                 DrillPicks=[drills(("product category: Bikes", "product_subcategory"))],
                 FollowUp=[follow(("documents", "Touring Bikes", "Any Touring promotions?"))],
                 Summary=[summary(bad), summary(bad)])
    a = ask(Q1, investigator(p, docs=documents(FakeRagProvider(), indexed=True)))
    assert a.answer_mode == "code" and a.check["ok"] is True
    assert a.text.startswith("Reseller sales rose from 7,534,276 in Q4 2012 to 10,542,661 in "
                             "Q1 2013 (+3,008,385, +39.9%). By product category: Bikes ")
    assert a.text.endswith("At the same time, 2 promotions ran (Touring-1000 Promotion, "
                           "Touring-3000 Promotion).") or a.text.endswith(
        "At the same time, 2 promotions ran (Touring-3000 Promotion, Touring-1000 Promotion).")


def test_every_model_sentence_dropped_gives_the_same_code_answer(june_store: str) -> None:
    a = june_answer(june_store, "Total units sold fell by 5,311.")
    assert a.answer_mode == "code"
    assert a.text.endswith(f"{JUNE_CHANNEL} {JUNE_FORECAST}")


# --- the forecast verdict is code's line, in both answer modes -----------------------------------

JUNE_MOVERS = ("Reseller accounts for 111.8% of the fall, while Internet moved the other way. "
               "Components accounts for 35.0% of the fall.")


def test_june_model_mode_ends_with_the_forecast_line_once(june_store: str) -> None:
    a, rec = june_record(june_store, JUNE_MOVERS)
    assert a.answer_mode == "model" and a.check["ok"] is True
    assert a.text.endswith(f"{JUNE_MOVERS} {JUNE_FORECAST}")
    assert a.text.count("Forecast check") == 1 and a.text.count("80% band") == 1
    assert rec["code_lines_after_summary"] == ["forecast"]
    assert "dropped_forecast_sentences" not in rec


def test_a_model_sentence_about_the_forecast_is_dropped_and_the_code_line_stays_once(
        june_store: str) -> None:
    said = "The actual 9,662 units were outside the forecast's p50 of 11,505."
    a, rec = june_record(june_store, f"{JUNE_MOVERS} {said}")
    assert a.answer_mode == "model"
    assert rec["dropped_forecast_sentences"] == [said]
    assert said not in a.text and a.text.count("Forecast check") == 1
    assert a.text.endswith(f"{JUNE_MOVERS} {JUNE_FORECAST}")


def test_only_forecast_sentences_left_means_the_code_answer(june_store: str) -> None:
    a, rec = june_record(june_store, "The forecast expected 11,505 units.")
    assert rec["all_sentences_spoke_of_the_forecast"] is True
    assert a.answer_mode == "code" and a.text.count("Forecast check") == 1
    assert a.text.endswith(f"{JUNE_CHANNEL} {JUNE_FORECAST}")


def test_inside_the_band_the_code_line_says_inside() -> None:
    """The fixture store's November 2013 backtest: actual 1,547, p50 1,540, inside its band."""
    import tempfile

    from eval.fixture_store import build_store
    store = str(build_store(Path(tempfile.mkdtemp()) / "forecast_store.sqlite"))
    movers = "Reseller accounts for 228.8% of the rise, while Internet moved the other way."
    p = RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                 DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(movers)])
    a = ask("Why did total units change in November 2013?",
            investigator(p, docs=documents(RoleFake(RagAnswer=[rag(), rag(), rag()])),
                         forecasts=store))
    assert a.answer_mode == "model" and a.check["ok"] is True
    assert a.text.endswith(f"{movers} Forecast check: the actual 1,547 total units in November "
                           "2013 was inside the 80% band the forecast expected (p50 1,540).")


def test_december_with_a_store_gets_no_forecast_line() -> None:
    """Not comparable (reseller data stops inside the periods): the answer text is unchanged;
    the data-gap lead already says why."""
    import tempfile

    from eval.fixture_store import build_store
    store = str(build_store(Path(tempfile.mkdtemp()) / "forecast_store.sqlite"))
    kept = "Reseller accounts for 102.8% of the fall, while Internet moved the other way."
    p = RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                 DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(kept)])
    a = ask(DEC, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(RESELLER_NOTE)] * 3)),
                              forecasts=store))
    w = WireInvestigation.model_validate(a.investigation)
    assert any(f.agent == "forecast" for f in w.findings)        # the forecast agent ran
    assert a.answer_mode == "model" and a.text.endswith(kept)
    assert "Forecast check" not in a.text


def test_q1_has_no_forecast_line(tmp_path) -> None:
    """Q1 is reseller sales: one channel, no forecast record, so nothing is added."""
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    text = "Bikes accounts for 68.8% of the rise."
    p = RoleFake(Plan=[plan(("sales", "Which products account for the rise?"),
                            ("forecast", "Was it expected?"),
                            ("documents", "What promotions ran?"))],
                 CutPicks=[cuts("product_category")],
                 DrillPicks=[drills(("product category: Bikes", "product_subcategory"))],
                 FollowUp=[follow(("documents", "Touring Bikes", "Any Touring promotions?"))],
                 Summary=[summary(text)])
    a = ask(Q1, investigator(p, docs=documents(FakeRagProvider(), indexed=True)))
    assert a.answer_mode == "model" and a.text.endswith(text)
    assert "Forecast check" not in a.text
