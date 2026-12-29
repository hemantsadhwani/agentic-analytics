"""The pure parts of the serving benchmark (finetuning/reader/bench.py): percentiles, cost maths,
the stream parser and the per-cell summary. The network part runs only on the GPU box."""

import math

import pytest

from finetuning.reader import bench
from finetuning.reader.bench import Record


def test_percentile_interpolates():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert bench.percentile(xs, 50) == 3.0
    assert bench.percentile(xs, 0) == 1.0
    assert bench.percentile(xs, 100) == 5.0
    assert bench.percentile(xs, 95) == pytest.approx(4.8)
    assert bench.percentile([4.0, 1.0], 50) == 2.5  # order of input does not matter


def test_percentile_edges():
    assert bench.percentile([], 50) == 0.0
    assert bench.percentile([7.0], 99) == 7.0


def test_cost_per_1k_requests():
    # 1 request a second for an hour = 3,600 requests for $1.208 -> $0.3356 per 1,000
    assert bench.cost_per_1k_requests(1.0, 1.208) == pytest.approx(0.33556, rel=1e-4)
    assert bench.cost_per_1k_requests(10.0, 1.208) == pytest.approx(0.033556, rel=1e-4)
    assert bench.cost_per_1k_requests(0.0) == math.inf


def test_nova_cost_and_break_even():
    per_req = bench.nova_cost_per_request(1000, 100)
    assert per_req == pytest.approx(0.000035 + 0.000014)
    # the box costs $1.208/3600 per second; Nova costs per_req per request
    assert bench.break_even_rps(per_req, 1.208) == pytest.approx(1.208 / 3600 / per_req)
    assert bench.break_even_rps(0.0) == math.inf


def test_parse_sse_line():
    assert bench.parse_sse_line('data: {"a": 1}') == {"a": 1}
    assert bench.parse_sse_line("data: [DONE]") is None
    assert bench.parse_sse_line("") is None
    assert bench.parse_sse_line(": keep-alive") is None
    assert bench.parse_sse_line("data: {broken") is None


def test_is_json_object():
    assert bench.is_json_object('{"status": "answer"}')
    assert not bench.is_json_object("[1, 2]")
    assert not bench.is_json_object("Sure! {")


def test_summarise_cell():
    recs = [Record(ok=True, ttft_s=0.1, latency_s=1.1, prompt_tokens=1200, output_tokens=51,
                   valid_json=True) for _ in range(9)]
    recs.append(Record(ok=False, error="HTTP 500"))
    setup = bench.Setup(precision="bf16", prefix_cache="on", structured="on", concurrency=4)
    cell = bench.summarise(recs, 3.0, setup, price_per_hour=1.208)
    assert cell.requests == 10 and cell.ok == 9 and cell.errors == 1
    assert cell.requests_per_s == pytest.approx(3.0)
    assert cell.ttft_ms["p50"] == pytest.approx(100.0)
    assert cell.latency_ms["p99"] == pytest.approx(1100.0)
    assert cell.tpot_ms_p50 == pytest.approx(20.0)  # (1.1 - 0.1) s over 50 tokens
    assert cell.output_tokens_per_s == pytest.approx(9 * 51 / 3.0, rel=1e-3)
    assert cell.valid_json_share == 1.0
    assert cell.cost_per_1k_requests_usd == pytest.approx(bench.cost_per_1k_requests(3.0), rel=1e-3)
    assert cell.break_even_requests_per_s > 0


def test_summarise_all_failed():
    setup = bench.Setup(precision="bf16", prefix_cache="off", structured="off", concurrency=1)
    cell = bench.summarise([Record(ok=False)], 1.0, setup)
    assert cell.ok == 0 and cell.requests_per_s == 0.0 and cell.valid_json_share == 0.0


def test_requests_for():
    assert bench.requests_for(1) == bench.MIN_REQUESTS
    assert bench.requests_for(64) == 256
