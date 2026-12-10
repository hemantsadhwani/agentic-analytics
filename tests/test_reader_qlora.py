"""The QLoRA arm's pure parts: the shared pilot subset, the manifest hash, the source bundle."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile

import pytest

from finetuning.reader import config, sm_job
from finetuning.reader.nova_job import stratified_indices

TRAIN_HF = config.DATA_DIR / "hf" / "train.jsonl"
HAVE_DATA = (config.DATA_DIR / "examples.jsonl").exists() and TRAIN_HF.exists()


def _rows(n: int) -> list[dict]:
    kinds = ["total", "rank", "refuse"]
    return [{"kind": kinds[i % 3], "metric": None if i % 3 == 2 else f"m{i % 5}",
             "family": f"out_of_scope:{i % 2}"} for i in range(n)]


def test_stratified_subset_is_deterministic_and_sized():
    rows = _rows(300)
    a, b = stratified_indices(rows, 100), stratified_indices(rows, 100)
    assert a == b and len(a) == 100 and len(set(a)) == 100
    assert a == sorted(a) and all(0 <= i < 300 for i in a)


def test_build_train_manifest_hash_matches_text():
    lines = [json.dumps({"messages": [{"role": "user", "content": f"q{i}"}]}) for i in range(10)]
    text, man = sm_job.build_train("pilot", lines, [1, 3, 5])
    assert man["rows"] == 3 and text.count("\n") == 3
    assert man["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert man["indices_sha256"] == hashlib.sha256(json.dumps([1, 3, 5]).encode("utf-8")).hexdigest()


def test_source_bundle_has_trainer_and_requirements():
    with tarfile.open(fileobj=io.BytesIO(sm_job.source_bundle()), mode="r:gz") as tar:
        names = set(tar.getnames())
        req = tar.extractfile("requirements.txt").read().decode()
    assert names == {"train_qlora.py", "requirements.txt"}
    assert "peft" in req and "bitsandbytes" in req
    assert sm_job.source_bundle() == sm_job.source_bundle()        # reproducible bytes


def test_cost_maths():
    assert sm_job.cost_usd(3600) == sm_job.USD_PER_HOUR
    assert sm_job.cost_usd(0) == 0


@pytest.mark.skipif(not HAVE_DATA, reason="reader data set not built")
def test_pilot_rows_are_the_nova_pilot_rows():
    n = len([x for x in TRAIN_HF.read_text(encoding="utf-8").splitlines() if x])
    keep = sm_job.subset_indices("pilot", n)
    assert len(keep) == sm_job.PILOT_SIZE
    assert sm_job.subset_indices("full", n) == list(range(n))


def test_reprompt_keeps_the_answer_byte_for_byte():
    line = json.dumps({"messages": [{"role": "system", "content": "old"},
                                    {"role": "user", "content": "q"},
                                    {"role": "assistant", "content": "{\"status\":\"answer\"}"}]})
    out = json.loads(sm_job.reprompt(line, "NEW", "reworded q"))
    assert [m["content"] for m in out["messages"]] == ["NEW", "reworded q", "{\"status\":\"answer\"}"]
    assert json.loads(sm_job.reprompt(line, "NEW"))["messages"][1]["content"] == "q"
