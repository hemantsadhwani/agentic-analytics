"""The question-reader data set: every label verified, splits clean, formats valid, deterministic."""

from __future__ import annotations

import json
import re

import pytest

from finetuning.reader import config, generate, verify
from finetuning.reader.schema import ReadRequest
from finetuning.reader.vocab import load
from finetuning.section_writer.train_job import validate_jsonl

pytestmark = pytest.mark.skipif(not config.WAREHOUSE.exists(), reason="needs samples/adventureworks.sqlite")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    rows, dropped, ex, n_eval = generate.build(scale=0.05)
    out = tmp_path_factory.mktemp("reader")
    manifest = generate.write(out, (rows, dropped, ex, n_eval), 0.05)
    return rows, manifest, out


def test_every_row_is_a_valid_request_and_passes_the_code_checks(built):
    rows, _, _ = built
    vocab = load()
    for r in rows:
        req = ReadRequest(**r["request"])
        assert verify.check(r["question"], req, vocab) is None, r["question"]


def test_every_split_and_status_is_present(built):
    rows, _, _ = built
    for split in generate.SPLITS:
        assert {r["status"] for r in rows if r["split"] == split} == {"answer", "ask_back", "refuse"}
        assert {r["kind"] for r in rows if r["split"] == split} >= set(generate.ANSWER_KINDS)


def test_questions_are_unique_across_splits(built):
    rows, _, _ = built
    keys = [generate.norm(r["question"]) for r in rows]
    assert len(keys) == len(set(keys))


def test_held_out_words_and_values_never_appear_in_train(built):
    rows, _, _ = built
    vocab = load()
    train = [r for r in rows if r["split"] == "train"]
    held_words = [w for m in vocab.metrics.values() for w in m.heldout_words]
    held_values = {v.lower() for c in vocab.columns.values() for v in c.heldout_values}
    for r in train:
        q = r["question"].lower()
        assert not any(re.search(rf"\b{re.escape(w)}\b", q) for w in held_words), q
        assert not {f["phrase"] for f in r["request"]["filters"]} & held_values, q


def test_no_question_matches_an_evaluation_set(built):
    rows, _, _ = built
    evals = generate.eval_questions()
    assert evals, "the golden chat questions should be found"
    assert not {generate.norm(r["question"]) for r in rows} & evals


def test_the_checker_rejects_a_wrong_label():
    vocab = load()
    q = "Top 5 products by revenue in 2013"
    good = ReadRequest(status="answer", metric="total_sales", group_by=["DimProduct.EnglishProductName"],
                       time="2013", rank={"order": "top", "n": 5})
    assert verify.check(q, good, vocab) is None
    assert verify.check(q, good.model_copy(update={"time": "2012"}), vocab)
    assert verify.check(q, good.model_copy(update={"grain": "month"}), vocab)
    # reseller name is not reachable from internet sales
    bad = good.model_copy(update={"metric": "internet_sales", "group_by": ["DimReseller.ResellerName"]})
    assert verify.check(q, bad, vocab) == "column not reachable from the metric"


def test_formats_and_manifest(built):
    rows, manifest, out = built
    problems, n, _ = validate_jsonl(out / "nova" / "train.jsonl")
    assert problems == [] and n == manifest["rows_per_split"]["train"]
    first = json.loads((out / "hf" / "train.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant"]
    ReadRequest(**json.loads(first["messages"][2]["content"]))
    assert manifest["g1_data_gate"]["pass"] is False      # a scaled-down copy never passes G1


def test_the_build_is_deterministic():
    a, *_ = generate.build(scale=0.02)
    b, *_ = generate.build(scale=0.02)
    assert a == b
