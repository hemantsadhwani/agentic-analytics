"""The fine-tuning path (ADR-0027), offline: data set, time split, arms, gate, training job.

No test calls AWS or a model: providers are the offline fakes, the training job is a dry run.
"""

from __future__ import annotations

import json
import socket
import sqlite3
import sys
from pathlib import Path

import pytest

from agentic_reporting.draft import SYSTEM_PROMPT, SectionDraft
from agentic_reporting.providers.fake import FabricatingProvider, FactsFakeProvider
from agentic_reporting.providers.testing import FakeProvider
from finetuning import nova as config
from finetuning import train_job
from finetuning.section_writer import asof, bronze, dataset, evaluate, gate
from finetuning.section_writer.metrics import levenshtein, summarise, unchanged, word_distance
from finetuning.section_writer.style_rules import build_rules

ROOT = Path(__file__).resolve().parent.parent
AW_DB = ROOT / "samples" / "adventureworks.sqlite"
needs_aw = pytest.mark.skipif(not AW_DB.is_file(), reason="AdventureWorks sample not loaded "
                                                         "(python samples/load_adventureworks.py)")

Q = {"columns": ["region", "revenue"], "rows": [["North", 100.0], ["South", 50.0]],
     "facts": {"revenue[0]": 100.0, "revenue[1]": 50.0}, "dates_ok": [], "truncated": False}
CHECKS = {"all_sections": {"forbidden_words": ["guaranteed"]},
          "sections": {"by_region": {"required_facts": ["revenue"]}}}
LONG = ("North led with revenue of 100.0 and South followed with revenue of 50.0, which "
        "together make up every region in the result for this month.")


def tag(month: str) -> str:
    """A word that names the month, unique to its text (the checker skips identifiers)."""
    return "m" + month.replace("-", "")


def text_for(month: str) -> str:
    return f"North led with revenue of 100.0, ahead of South at 50.0 ({tag(month)})."


def row(month: str, *, edited: bool = False, text: str | None = None, source: str = "gate",
        decision: str = "approved", reason: str | None = None, thread: str | None = None,
        decided_at: str | None = None, **kw) -> dict:
    text = text if text is not None else text_for(month)
    r = {"schema": 1, "source": source, "thread": thread or f"{source}-{month}", "skill": "tiny",
         "skill_version": "v1", "skill_checks": CHECKS, "decision": decision, "reviewer": "asha",
         "model": "fake/x", "decided_at": decided_at or f"{month}-28T00:00:00+00:00",
         "report_month": month, "section_id": "by_region", "heading": "Revenue by region",
         "instruction": "Say which region led.", "max_words": 80, "query": Q,
         "forecast_meta": None, "draft_text": text if source == "bronze" else LONG,
         "draft_ok": True, "published_text": text if decision == "approved" else None,
         "edited": edited, "reason": reason if edited else None}
    r.update(kw)
    return r


def replay_rows(months: list[str] | None = None) -> list[dict]:
    """One reviewed section per month; every other month edited for being too long."""
    months = months or asof.months()
    return [row(m, edited=i % 2 == 0, reason="too_long") for i, m in enumerate(months)]


# ------------------------------------------------------------------ metrics
def test_word_edit_distance():
    assert levenshtein(["a", "b", "c"], ["a", "x", "c", "d"]) == 2
    assert word_distance("same words here", "same words here") == 0.0
    assert word_distance("one two", "three four") == 1.0
    assert word_distance("", "") == 0.0
    assert round(word_distance("a b c d e f g h i j", "a b c d e f g h i k"), 2) == 0.1
    assert unchanged(0.1) and not unchanged(0.11) and not unchanged(None)


def test_summarise_counts_a_failed_draft_as_a_rewrite():
    rows = [{"distance": 0.0, "first_pass": True, "usd": 0.01, "seconds": 1.0, "failure": None,
             "unverified": 0},
            {"distance": None, "first_pass": False, "usd": 0.01, "seconds": 1.0,
             "failure": "ValueError", "unverified": 0}]
    s = summarise(rows)
    assert (s["mean_distance"], s["unchanged_share"], s["first_pass_rate"]) == (0.5, 0.5, 0.5)
    assert s["usd_per_passing_section"] == 0.02 and s["draft_failures"] == 1


# ------------------------------------------------------------------ grades and drops
def test_grades_gold_silver_bronze():
    ex, _ = dataset.example_of(row("2012-05", edited=True, reason="wording"))
    assert ex["grade"] == "gold" and ex["reason"] == "wording"
    assert dataset.example_of(row("2012-05"))[0]["grade"] == "silver"
    ex, why = dataset.example_of(row("2012-05", source="bronze", decision="auto"), bronze="train")
    assert ex["grade"] == "bronze" and why is None


@pytest.mark.parametrize("r, mode, why", [
    (row("2012-05", decision="rejected"), "off", "report rejected"),
    (row("2012-05", published_text=None), "off", "section not drafted"),
    (row("2012-05", text="North led with revenue of 123.4."), "off", "fails the number checker: 123.4"),
    (row("2012-05", text="North led with revenue of [unverified]."), "off", "published with [unverified]"),
    (row("2012-05", text="North led, guaranteed, with revenue of 100.0."), "off", "breaks a skill rule"),
    (row("2012-05", text="North led the regions."), "off", "breaks a skill rule"),
    (row("2011-12"), "off", "outside the time window"),
    (row("2013-12"), "off", "outside the time window"),
    (row("2012-05", forecast_meta={"trained_through": "2013-11"}), "off", "leak the future"),
    (row("2012-05", source="bronze", decision="auto"), "off", "bronze not used here"),
    (row("2013-05", source="bronze", decision="auto"), "train", "bronze not used here"),
    (row("2012-05", source="bronze", decision="auto", draft_ok=False), "all", "did not pass"),
    (row("2012-05", text="North led. User: revenue of 100.0."), "off", "reserves"),
])
def test_a_bad_target_is_dropped_with_its_reason(r, mode, why):
    ex, reason = dataset.example_of(r, mode)
    assert ex is None and why in reason


def test_a_target_failing_the_number_checker_is_dropped_and_counted(tmp_path):
    rows = [*replay_rows(), row("2012-06", thread="bad", text="North led with revenue of 123.4.")]
    examples, dropped = dataset.build(rows)
    m = dataset.write(tmp_path, examples, dropped)
    assert {"id": "bad:by_region", "reason": "fails the number checker: 123.4"} in m["dropped"]["rows"]
    assert m["dropped"]["by_reason"]["fails the number checker"] == 1
    assert "bad:by_region" not in {e["id"] for e in examples}


def test_the_best_grade_wins_a_duplicate():
    rows = [row("2012-05", thread="a"), row("2012-05", thread="b", edited=True, reason="wording"),
            row("2012-05", thread="c", source="bronze", decision="auto")]
    examples, dropped = dataset.build(rows, bronze="all")
    assert [(e["thread"], e["grade"]) for e in examples] == [("b", "gold")]
    assert sorted(d["id"] for d in dropped) == ["a:by_region", "c:by_region"]


def test_targets_carry_citations_the_checker_worked_out():
    ex, _ = dataset.example_of(row("2012-05"))
    assert ex["target_numbers"] == [{"value": 100.0, "fact_key": "revenue[0]"},
                                    {"value": 50.0, "fact_key": "revenue[1]"}]


# ------------------------------------------------------------------ the time split
def test_split_by_time_never_random():
    assert dataset.split_of("2012-01") == dataset.split_of("2013-03") == "train"
    assert dataset.split_of("2013-04") == dataset.split_of("2013-11") == "test"
    assert dataset.split_of("2011-12") is dataset.split_of("2013-12") is dataset.split_of(None) is None


def test_no_test_month_reaches_train_jsonl(tmp_path):
    examples, dropped = dataset.build(replay_rows())
    m = dataset.write(tmp_path, examples, dropped)
    train_text = (tmp_path / "train.jsonl").read_text(encoding="utf-8")
    test_text = (tmp_path / "test.jsonl").read_text(encoding="utf-8")
    for month in asof.months():
        in_train = tag(month) in train_text
        assert in_train == (month <= config.TRAIN_LAST), month
        assert (tag(month) in test_text) == (month >= config.TEST_FIRST), month
    assert m["split"]["train_months"][-1] == "2013-03" and m["split"]["test_months"][0] == "2013-04"
    assert (m["counts"]["train"]["total"], m["counts"]["test"]["total"]) == (15, 8)


def test_b2_never_shows_a_test_month(tmp_path):
    """Every prompt any arm sends: no test month's approved text may appear in it."""
    examples, _ = dataset.build(replay_rows())
    spy = FactsFakeProvider()
    evaluate.run_arms(examples, "rules", {"B2": spy}, echo=lambda *_: None)
    prompts = "\n".join(c["system"] + c["messages"][0]["content"] for c in spy.calls)
    assert len(spy.calls) == 8
    for month in asof.months():
        if month >= config.TEST_FIRST:
            assert tag(month) not in prompts, f"test month {month} leaked into a prompt"
    assert tag("2013-03") in prompts and evaluate.EXAMPLES_MARKER in prompts   # retrieval works


def test_retrieve_refuses_a_mislabelled_example():
    examples, _ = dataset.build(replay_rows())
    test_ex = next(e for e in examples if e["report_month"] == "2013-05")
    later = {**next(e for e in examples if e["report_month"] == "2013-06"), "split": "train",
             "grade": "gold"}
    with pytest.raises(evaluate.LeakError):
        evaluate.retrieve(test_ex, [later])
    picked = evaluate.retrieve(test_ex, [e for e in examples if e["split"] == "train"])
    assert len(picked) == 3 and all(p["report_month"] <= config.TRAIN_LAST for p in picked)
    assert [p["grade"] for p in picked] == ["gold", "gold", "gold"]       # gold first


def test_style_rules_read_train_months_only():
    rows = [row("2012-02", edited=True, reason="too_long"), row("2012-03", edited=True, reason="too_long"),
            row("2013-05", edited=True, reason="hedging"), row("2013-06", edited=True, reason="hedging")]
    rules = build_rules(dataset.build(rows)[0])
    assert "Keep it short" in rules and "2 edits: too_long" in rules
    assert "forecast" not in rules                       # the hedging edits are test months
    assert "No rule yet" in build_rules([])


# ------------------------------------------------------------------ the Nova JSONL shape
def test_train_jsonl_is_the_nova_chat_format(tmp_path):
    examples, dropped = dataset.build(replay_rows())
    dataset.write(tmp_path, examples, dropped)
    lines = [json.loads(x) for x in (tmp_path / "train.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 15
    for rec in lines:
        assert list(rec) == ["schemaVersion", "system", "messages"]
        assert rec["schemaVersion"] == "bedrock-conversation-2024"
        assert rec["system"] == [{"text": SYSTEM_PROMPT}]
        assert [m["role"] for m in rec["messages"]] == ["user", "assistant"]
        assert "QUERY_RESULT_JSON:" in rec["messages"][0]["content"][0]["text"]
        target = SectionDraft.model_validate_json(rec["messages"][1]["content"][0]["text"])
        assert target.numbers_used and "North led" in target.text
        assert train_job.record_problems(rec) == []
    problems, n, tokens = train_job.validate_jsonl(tmp_path / "train.jsonl")
    assert problems == [] and n == 15 and tokens > 0


@pytest.mark.parametrize("rec, problem", [
    ({"messages": [{"role": "user", "content": [{"text": "a"}]},
                   {"role": "assistant", "content": [{"text": "b"}]}]}, "schemaVersion"),
    ({"schemaVersion": "x", "messages": [{"role": "assistant", "content": [{"text": "a"}]},
                                         {"role": "user", "content": [{"text": "b"}]}]}, "start with user"),
    ({"schemaVersion": "x", "messages": [{"role": "user", "content": [{"text": "a"}]},
                                         {"role": "user", "content": [{"text": "b"}]},
                                         {"role": "assistant", "content": [{"text": "c"}]}]}, "alternate"),
    ({"schemaVersion": "x", "messages": [{"role": "user", "content": [{"image": {}}]},
                                         {"role": "assistant", "content": [{"text": "b"}]}]}, "{text}"),
    ({"schemaVersion": "x", "messages": [{"role": "user", "content": [{"text": "System: hi"}]},
                                         {"role": "assistant", "content": [{"text": "b"}]}]}, "reserved"),
])
def test_record_problems_catch_bad_records(rec, problem):
    assert any(problem in p for p in train_job.record_problems(rec))


def test_too_few_records_is_a_problem(tmp_path):
    examples, dropped = dataset.build(replay_rows(asof.months("2012-01", "2012-03")))
    dataset.write(tmp_path, examples, dropped)
    problems, n, _ = train_job.validate_jsonl(tmp_path / "train.jsonl")
    assert n == 3 and any("needs 8 to 20000" in p for p in problems)


def test_the_manifest_hash_is_stable(tmp_path):
    a = dataset.write(tmp_path / "a", *dataset.build(replay_rows()))
    b = dataset.write(tmp_path / "b", *dataset.build(list(reversed(replay_rows()))))
    assert a["content_sha256"] == b["content_sha256"]
    assert (a["reviewed"], a["edited"], a["bronze_examples"]) == (23, 12, 0)


def test_the_build_dataset_cli(tmp_path, capsys):
    from agentic_reporting import reviews
    from finetuning.section_writer.build_dataset import main
    reviews.write_jsonl(replay_rows(), tmp_path / "reviews.jsonl")
    reviews.write_jsonl([row(m, source="bronze", decision="auto") for m in ("2012-01", "2013-06")],
                        tmp_path / "bronze.jsonl")
    assert main(["--reviews", str(tmp_path / "reviews.jsonl"), "--bronze-file",
                 str(tmp_path / "bronze.jsonl"), "--bronze", "train", "--out", str(tmp_path / "d")]) == 0
    out = capsys.readouterr().out
    assert "train   15" in out and "bronze 0 (never counted" in out
    for name in ("train.jsonl", "test.jsonl", "examples.jsonl", "style_rules.md", "manifest.json"):
        assert (tmp_path / "d" / name).is_file()


# ------------------------------------------------------------------ the arms
def test_the_arms_offline(tmp_path):
    examples, _ = dataset.build(replay_rows())
    result = evaluate.run_arms(examples, "rules", {"B0": FactsFakeProvider(), "B1": FactsFakeProvider(),
                                                   "B3": FabricatingProvider(), "FT": FactsFakeProvider()},
                               echo=lambda *_: None)
    arms = result["arms"]
    assert set(arms) == {"B0", "B1", "B3", "FT"} and result["test_sections"] == 8
    assert arms["B0"]["first_pass_rate"] == 1.0 and arms["B0"]["unverified_numbers"] == 0
    assert arms["B3"]["first_pass_rate"] == 0.0 and arms["B3"]["unverified_numbers"] == 8
    assert arms["FT"]["draft_failures"] == 0 and arms["FT"]["first_pass_rate"] == 1.0
    assert 0 < arms["B0"]["mean_distance"] < 1


def test_the_ft_arm_is_asked_for_plain_text_and_b0_for_the_schema():
    examples, _ = dataset.build(replay_rows())
    ex = next(e for e in examples if e["split"] == "test")
    b0, ft = FakeProvider([SectionDraft(text="North 100.0.")]), FakeProvider(
        [SectionDraft(text="North 100.0.").model_dump_json()])
    evaluate.score_section("B0", b0, ex, "rules", [])
    evaluate.score_section("FT", ft, ex, "rules", [])
    assert b0.calls[0]["schema"] is SectionDraft and ft.calls[0]["schema"] is None
    assert ft.calls[0]["system"] == SYSTEM_PROMPT == b0.calls[0]["system"]
    assert evaluate.system_prompt("B1", "RULES").endswith("RULES")


def test_a_broken_reply_is_a_draft_failure_not_a_crash():
    examples, _ = dataset.build(replay_rows())
    ex = next(e for e in examples if e["split"] == "test")
    r = evaluate.score_section("B0", FakeProvider([RuntimeError("throttled")]), ex, "", [])
    assert r["failure"].startswith("RuntimeError") and r["distance"] is None and not r["first_pass"]


def test_the_arms_stop_at_the_cost_cap():
    examples, _ = dataset.build(replay_rows())
    p = FakeProvider([SectionDraft(text="North 100.0.")] * 8, cost_per_call=0.01)
    result = evaluate.run_arms(examples, "", {"B0": p, "B1": FactsFakeProvider()}, max_usd=0.015,
                               echo=lambda *_: None)
    assert len(result["rows"]["B0"]) == 2 and "cost cap" in result["stopped"]
    assert "B1" not in result["arms"] and not result["arms"]["B0"]["complete"]


def test_the_evaluate_cli_offline(tmp_path):
    examples, dropped = dataset.build(replay_rows())
    dataset.write(tmp_path, examples, dropped)
    (tmp_path / "style_rules.md").write_text(build_rules(examples), encoding="utf-8")
    assert evaluate.main(["--examples", str(tmp_path / "examples.jsonl"),
                          "--out", str(tmp_path / "r.json")]) == 0
    r = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert set(r["arms"]) == {"B0", "B1", "B2", "B3"}               # FT skipped: no model id
    with pytest.raises(SystemExit):                                  # real calls need a cap
        evaluate.main(["--examples", str(tmp_path / "examples.jsonl"), "--provider",
                       "bedrock-converse", "--out", str(tmp_path / "r2.json")])


def test_golden_reports_with_the_fake_have_no_unverified(monkeypatch):
    if not AW_DB.is_file():
        pytest.skip("AdventureWorks sample not loaded")
    n, usd = evaluate.golden_unverified(FactsFakeProvider())
    assert (n, usd) == (0, 0.0)


# ------------------------------------------------------------------ the gate
def manifest(reviewed=120, edited=35, bronze=0, train=("2012-01", "2013-03"),
             test=("2013-04", "2013-11")):
    return {"reviewed": reviewed, "edited": edited, "bronze_examples": bronze,
            "split": {"rule": "time", "train_months": list(train), "test_months": list(test),
                      "threads_in_both": []}}


def arms(**over):
    base = {"B0": {"mean_distance": 0.40, "unchanged_share": 0.30, "first_pass_rate": 0.90,
                   "usd_per_passing_section": 0.0005},
            "B2": {"mean_distance": 0.30, "unchanged_share": 0.50, "first_pass_rate": 0.90,
                   "usd_per_passing_section": 0.0006},
            "B3": {"mean_distance": 0.28, "unchanged_share": 0.55, "first_pass_rate": 0.95,
                   "usd_per_passing_section": 0.0030},
            "FT": {"mean_distance": 0.20, "unchanged_share": 0.70, "first_pass_rate": 0.92,
                   "usd_per_passing_section": 0.0002, "golden_unverified": 0}}
    for arm, fields in over.items():
        base[arm] = {**base[arm], **fields}
    return {"arms": base}


def test_the_gate_promotes_when_every_rule_passes():
    g = gate.decide(manifest(), arms())
    assert all(r.passed for r in g.rules) and g.promoted and g.ship == "FT" and g.advice == "train"
    assert len(g.rules) == 8 and g.lines()[-1] == "Decision: ship FT (FT promoted)"


@pytest.mark.parametrize("m, why", [
    (manifest(reviewed=99), "99 reviewed sections (needs at least 100)"),
    (manifest(edited=29), "29 of them edited by a person (needs at least 30)"),
    (manifest(train=("2012-01", "2013-04")), "time split"),
    (manifest(test=()), "train or test is empty"),
])
def test_g1_fails_and_blocks_training(m, why):
    g = gate.decide(m, arms())
    [fail] = [r for r in g.rules if not r.passed]
    assert fail.gate == "G1" and why in fail.reason
    assert not g.promoted and g.ship == "B2" and g.advice.startswith("keep reviewing")


def test_g1_says_bronze_is_not_counted():
    [first, *_] = gate.g1(manifest(reviewed=60, bronze=90))
    assert not first.passed and "90 bronze sections are not counted" in first.reason


def test_g1_needs_both_thresholds_exactly():
    assert all(r.passed for r in gate.g1(manifest(reviewed=100, edited=30)))


def test_g2_headroom():
    assert gate.g2(arms(B2={"unchanged_share": 0.79})["arms"]).passed
    r = gate.g2(arms(B2={"unchanged_share": 0.80})["arms"])
    assert not r.passed and "80.0%" in r.reason
    assert not gate.g2({}).passed
    g = gate.decide(manifest(), arms(B2={"unchanged_share": 0.85, "mean_distance": 0.30}))
    assert g.advice.startswith("train once for the record") and g.promoted     # G2 is advice


@pytest.mark.parametrize("over, why", [
    ({"FT": {"mean_distance": 0.25}}, "relative"),                 # 16.7% better: not 20%
    ({"FT": {"first_pass_rate": 0.89}}, "first-pass rate"),
    ({"FT": {"golden_unverified": 1}}, "1 unverified numbers"),
    ({"FT": {"golden_unverified": None}}, "not run"),
    ({"FT": {"usd_per_passing_section": 0.004}}, "cost per passing section"),
    ({"B2": {"mean_distance": 0.0}}, "word for word"),
])
def test_each_g3_rule_can_block_promotion(over, why):
    g = gate.decide(manifest(), arms(**over))
    [fail] = [r for r in g.rules if not r.passed]
    assert fail.gate == "G3" and why in fail.reason and not g.promoted and g.ship == "B2"


def test_g3_exactly_twenty_percent_passes_and_no_ft_fails():
    assert gate.decide(manifest(), arms(FT={"mean_distance": 0.24})).promoted
    res = arms()
    del res["arms"]["FT"]
    [r] = gate.g3(res["arms"])
    assert not r.passed and "FT was not measured" in r.reason


def test_the_gate_cli(tmp_path, capsys):
    (tmp_path / "m.json").write_text(json.dumps(manifest()), encoding="utf-8")
    (tmp_path / "r.json").write_text(json.dumps(arms()), encoding="utf-8")
    assert gate.main(["--manifest", str(tmp_path / "m.json"), "--results", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert out.count("PASS") == 8 and "Decision: ship FT" in out


# ------------------------------------------------------------------ the training job
def test_hyper_parameters_follow_the_nova_ranges():
    assert train_job.hyper_parameters(1300) == {"epochCount": "2", "learningRate": "1e-05",
                                                "learningRateWarmupSteps": "2"}
    for bad in ({"epochs": 6}, {"learning_rate": 1e-3}):
        with pytest.raises(ValueError):
            train_job.hyper_parameters(100, **bad)


def test_build_request_has_the_api_fields():
    req = train_job.build_request(job_name="aref-1", model_name="aref-writer",
                                  role_arn="arn:aws:iam::<account>:role/r",
                                  places=train_job.S3Places("s3://bucket-a/t.jsonl", "s3://bucket-a/out/"),
                                  hyper=train_job.hyper_parameters(10))
    assert req["baseModelIdentifier"] == "amazon.nova-micro-v1:0:128k"
    assert req["customizationType"] == "FINE_TUNING" and "validationDataConfig" not in req
    assert {"jobName", "customModelName", "roleArn", "trainingDataConfig", "outputDataConfig"} <= set(req)
    with pytest.raises(ValueError):
        train_job.build_request(job_name="x", model_name="y", role_arn="r",
                                places=train_job.S3Places("http://x", "s3://bucket-a/o/"), hyper={})


def test_the_dry_run_makes_no_network_call(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS", None)
    examples, dropped = dataset.build(replay_rows())
    dataset.write(tmp_path, examples, dropped)

    def no_network(*a, **k):
        raise AssertionError("the dry run tried to open a network connection")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setitem(sys.modules, "boto3", None)           # importing boto3 would fail
    assert train_job.main(["--data", str(tmp_path / "train.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN: nothing was sent" in out and '"epochCount": "2"' in out
    assert "price not set" in out                             # no unchecked price in the code
    assert train_job.main(["--data", str(tmp_path / "train.jsonl"), "--submit"]) == 2


def test_an_invalid_file_stops_the_job(tmp_path):
    (tmp_path / "bad.jsonl").write_text('{"messages": []}\n', encoding="utf-8")
    assert train_job.main(["--data", str(tmp_path / "bad.jsonl")]) == 1


def test_no_price_without_a_source(monkeypatch):
    monkeypatch.setattr(config, "NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS", None)
    trained, line = train_job.estimate(1000, 2)
    assert trained == 2000 and "price not set" in line


def test_the_cost_line_uses_the_dated_price():
    """6 Dec 2026, AWS Price List API: $0.001 per 1K training tokens, $1.95 a month to keep."""
    trained, line = train_job.estimate(500_000, 2)
    assert trained == 1_000_000
    assert "about $1.00 to train" in line and "$1.95 a month" in line


# ------------------------------------------------------------------ as-of copies and bronze
def test_months_of_the_replay():
    ms = asof.months()
    assert (len(ms), ms[0], ms[-1]) == (23, "2012-01", "2013-11")
    assert asof.next_month("2012-12") == "2013-01"
    with pytest.raises(ValueError):
        asof.check_month("2013-13")


@needs_aw
def test_the_quarterly_report_runs_once_per_new_quarter(tmp_path):
    """The quarter comes from the data: Apr 2012 is the first copy that shows Q1 2012."""
    q = "quarterly-business-review"
    got = {m: asof.data_month(q, asof.make_asof_db(m, tmp_path / f"{m}.sqlite"))
           for m in ("2012-03", "2012-04", "2012-05", "2012-06")}
    assert got == {"2012-03": "2011-12", "2012-04": "2012-03", "2012-05": "2012-03",
                   "2012-06": "2012-06"}
    res = bronze.run(FactsFakeProvider(), tmp_path / "b.jsonl", 0, bronze.Plan(months=list(got), skills=[q]),
                     echo=lambda *_: None)
    assert res["reports"] == 2                    # Q4 2011 is outside the window; Q1 once


@needs_aw
def test_an_asof_copy_stops_at_the_month_end(tmp_path):
    db = asof.make_asof_db("2012-01", tmp_path / "a.sqlite")
    con = sqlite3.connect(db)
    for table in config.ASOF_TABLES:
        assert con.execute(f"SELECT MAX(OrderDate) FROM {table}").fetchone()[0] < "2012-02-01"
    con.close()
    con = sqlite3.connect(AW_DB)
    assert con.execute("SELECT MAX(OrderDate) FROM FactResellerSales").fetchone()[0] == "2013-11-29"
    con.close()


@needs_aw
def test_bronze_with_the_fake_provider(tmp_path):
    out = tmp_path / "bronze.jsonl"
    res = bronze.run(FactsFakeProvider(), out, 0, bronze.Plan(months=["2013-02", "2013-03"]),
                     echo=lambda *_: None)
    assert res["reports"] == 3 and res["usd"] == 0 and res["stopped"] is None
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    assert rows and all(r["source"] == "bronze" and r["draft_ok"] for r in rows)
    monthly = [r for r in rows if r["skill"] == "monthly-business-review"]
    assert {(r["asof_month"], r["report_month"]) for r in monthly} == {("2013-02", "2013-02"),
                                                                       ("2013-03", "2013-03")}
    assert "demand_outlook" not in {r["section_id"] for r in rows}    # no store: never the future
    examples, _ = dataset.build(rows, bronze="train")
    assert examples and all(e["grade"] == "bronze" and e["split"] == "train" for e in examples)


class PricedFake(FactsFakeProvider):
    name = "priced-fake"

    def complete(self, **kw):
        return super().complete(**kw).model_copy(update={"cost_usd": 0.001})


@needs_aw
def test_bronze_stops_at_the_cost_cap(tmp_path):
    res = bronze.run(PricedFake(), tmp_path / "b.jsonl", 0.003,
                     bronze.Plan(months=["2013-01", "2013-02"], skills=["monthly-business-review"]),
                     echo=lambda *_: None)
    assert "cost cap" in res["stopped"] and res["usd"] <= 0.004 and res["reports"] == 1


def test_bronze_needs_a_cap_for_a_paid_provider(tmp_path):
    with pytest.raises(ValueError, match="--max-usd above 0"):
        bronze.run(PricedFake(), tmp_path / "b.jsonl", 0, bronze.Plan(months=["2013-01"]))
