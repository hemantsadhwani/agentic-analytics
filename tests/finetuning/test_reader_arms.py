"""The reader's scorer, gates and pilot sampling (ADR-0032). Offline, no model calls."""

from __future__ import annotations

import hashlib
import json

import pytest

from finetuning.reader import arms, gate, nova_job


def _req(**kw):
    base = {"status": "answer", "reason": None, "metric": "total_sales", "group_by": [], "filters": [],
            "time": None, "grain": None, "compare": None, "rank": None}
    base.update(kw)
    return base


def _parsed(**kw):
    return arms.parse(json.dumps(_req(**kw)))


def test_parse_accepts_fenced_json_and_rejects_junk():
    assert arms.parse("```json\n" + json.dumps(_req()) + "\n```") is not None
    assert arms.parse("no json here") is None
    assert arms.parse('{"status": "maybe"}') is None


def test_same_meaning_is_correct_even_when_literal_fields_differ():
    exp = _req(time="2011")
    got = _parsed(time="2011", grain="year")          # one bucket: the grain changes nothing
    assert arms.outcome(exp, got) == "exact"
    assert not arms.strict_match(exp, got)


def test_grain_over_many_buckets_is_a_different_reading():
    exp = _req(time="2011 and 2012")
    assert arms.outcome(exp, _parsed(time="2011 and 2012", grain="year")) == "wrong"


def test_abstain_wrong_and_invalid():
    exp = _req(metric="total_units")
    assert arms.outcome(exp, arms.parse(json.dumps(_req(status="refuse", reason="unknown_metric",
                                                         metric=None)))) == "abstain"
    assert arms.outcome(exp, _parsed(metric="total_orders")) == "wrong"
    assert arms.outcome(exp, None) == "invalid"
    refuse = _req(status="refuse", reason="unknown_metric", metric=None)
    assert arms.outcome(refuse, _parsed()) == "wrong"


def test_summary_rates_and_percentiles():
    rows = [{"outcome": o, "strict": o == "exact", "expected_status": "answer", "latency_ms": ms,
             "input_tokens": 100, "output_tokens": 10}
            for o, ms in (("exact", 100), ("exact", 200), ("wrong", 300), ("invalid", 400))]
    s = arms.summarise(rows, (1.0, 2.0))
    assert s["exact_rate"] == 0.5 and s["wrong_rate"] == 0.25 and s["invalid_rate"] == 0.25
    assert s["latency_p50_ms"] == 300 and s["input_tokens_mean"] == 100
    assert s["cost_usd"] == pytest.approx(4 * (100 / 1e6 + 10 * 2 / 1e6))


def test_prompts_by_style():
    train = [{"id": str(i), "question": f"sales by color {i}", "status": "answer", "kind": "group",
              "request": _req()} for i in range(10)]
    full = "INSTR\n\nMETRICS:\n- total_sales: x\n- total_units: y"
    assert arms.build_prompt("tuned", "q", full, train) == arms.SYSTEM_PROMPT
    assert arms.build_prompt("full", "q", full, train) == full
    rag = arms.build_prompt("rag", "sales by color", full, train)
    assert "SIMILAR EXAMPLES" in rag and "total_sales" in rag


def _results(**exact):
    def arm(rate, wrong=0.0, invalid=0.0, refusals=1.0, p50=100.0, tokens=100.0):
        return {"summary": {"exact_rate": rate, "wrong_rate": wrong, "invalid_rate": invalid,
                            "refusal_correct_rate": refusals, "latency_p50_ms": p50,
                            "input_tokens_mean": tokens}}
    return {"arms": {k: arm(*v) if isinstance(v, tuple) else arm(v) for k, v in exact.items()}}


def test_g0_passes_on_wrong_readings_even_when_small_is_close():
    r = _results(teacher=(0.73, 0.25), nova_rag=(0.72, 0.23))
    assert all(x.ok for x in gate.g0(r, matcher_miss=0.5))
    assert not all(x.ok for x in gate.g0(r, matcher_miss=0.1))


def test_g2_needs_gain_over_small_and_over_teacher():
    ok = _results(teacher=0.73, nova_rag=0.72, nova_tuned_pilot=0.80)
    assert all(x.ok for x in gate.g2(ok))
    below_teacher = _results(teacher=0.90, nova_rag=0.72, nova_tuned_pilot=0.80)
    assert not all(x.ok for x in gate.g2(below_teacher))


def test_g3_rules():
    r = _results(teacher=(0.73, 0.25, 0, 0.75, 1000, 1500), nova_rag=0.72,
                 nova_tuned_full=(0.92, 0.01, 0, 0.95, 300, 120))
    assert all(x.ok for x in gate.g3_arm(r, "nova_tuned_full", golden_ok=True))
    assert not all(x.ok for x in gate.g3_arm(r, "nova_tuned_full", golden_ok=False))


def test_pilot_sample_is_deterministic_and_keeps_the_status_mix():
    rows = ([{"kind": "group", "metric": f"m{i % 5}", "family": "group:0", "status": "answer"}
             for i in range(770)]
            + [{"kind": "refuse", "metric": None, "family": "out_of_scope:0", "status": "refuse"}
               for _ in range(160)]
            + [{"kind": "ask_back", "metric": None, "family": "no_metric:0", "status": "ask_back"}
               for _ in range(70)])
    a = nova_job.stratified_indices(rows, 100)
    assert a == nova_job.stratified_indices(rows, 100) and len(a) == 100
    statuses = [rows[i]["status"] for i in a]
    assert statuses.count("refuse") == 16 and statuses.count("ask_back") == 7


def test_reader_prompt_matches_the_ontology():
    """The product's READER_PROMPT is the names prompt the tuned reader is trained on."""
    from agentic_reporting.agents.sales_chat.read_request import READER_PROMPT
    assert arms.ctx_prompt("any question", arms.full_system()) == READER_PROMPT


@pytest.mark.parametrize(("name", "sha256"), [
    ("READER_PROMPT", "7a1af579a533a7dac50b836d4e30247c456760ab6349a79b88bde21a23fad4bd"),
    ("SYSTEM_PROMPT", "8f0637de6d7ba00b7f4473d933a64149082b378462cae7cb13c68cb8e7af9be4"),
])
def test_the_prompt_the_reader_was_trained_on_is_pinned_byte_for_byte(name, sha256):
    """A changed byte means the tuned reader gets words it was never trained on: train again first."""
    from agentic_reporting.agents.sales_chat import read_request
    assert hashlib.sha256(getattr(read_request, name).encode("utf-8")).hexdigest() == sha256


def test_reword_checks_keep_the_meaning():
    from finetuning.reader import reword
    assert reword.metric_words_ok("How much did we make online in 2012?", "internet_sales")
    assert not reword.metric_words_ok("How much did we make in 2012?", "internet_sales")
    assert not reword.metric_words_ok("How many online orders in 2012?", "internet_sales")
    assert reword.metric_words_ok("Units shifted through dealers last year", "reseller_units")
    assert not reword.metric_words_ok("Dealer revenue last year", "total_sales")
