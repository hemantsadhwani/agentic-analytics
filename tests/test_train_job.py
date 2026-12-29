"""The Nova Micro training request (finetuning/train_job.py), offline: the file, the request, the cost."""

from __future__ import annotations

import json

import pytest

from finetuning import nova as config
from finetuning import train_job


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
    turns = [{"role": role, "content": [{"text": "a"}]} for role in ("user", "assistant")]
    line = json.dumps({"schemaVersion": "x", "messages": turns})
    (tmp_path / "train.jsonl").write_text("\n".join([line] * 3), encoding="utf-8")
    problems, n, _ = train_job.validate_jsonl(tmp_path / "train.jsonl")
    assert n == 3 and any("needs 8 to 20000" in p for p in problems)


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


def test_no_price_without_a_source(monkeypatch):
    monkeypatch.setattr(config, "NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS", None)
    trained, line = train_job.estimate(1000, 2)
    assert trained == 2000 and "price not set" in line


def test_the_cost_line_uses_the_dated_price():
    """6 Dec 2026, AWS Price List API: $0.001 per 1K training tokens, $1.95 a month to keep."""
    trained, line = train_job.estimate(500_000, 2)
    assert trained == 1_000_000
    assert "about $1.00 to train" in line and "$1.95 a month" in line
