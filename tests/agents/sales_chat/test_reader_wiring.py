"""The question reader in the chat (ADR-0032): asked only where word matching gives up, checked
in code, and never able to make an answer worse than the product gives without it."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.sales_chat.read_request import Filter, Rank, ReadRequest

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "samples" / "adventureworks.sqlite"
needs_db = pytest.mark.skipif(not DB.is_file(), reason="samples/adventureworks.sqlite missing")

TAKINGS = "What were the takings in Canada last month?"
TAKINGS_READ = ReadRequest(status="answer", metric="total_sales", time="last month",
                           filters=[Filter(column="DimSalesTerritory.SalesTerritoryRegion",
                                           phrase="canada")])
BOTTOM = "Bottom 3 products by internet sales in 2013"
BOTTOM_READ = ReadRequest(status="answer", metric="internet_sales", time="2013",
                          group_by=["DimProduct.EnglishProductName"],
                          rank=Rank(order="bottom", n=3))


def _reader(known: dict[str, ReadRequest] | None = None, invalid: set[str] | None = None):
    from agentic_reporting.agents.sales_chat.fallback import FallbackReader
    from agentic_reporting.agents.sales_chat.plain_json import FakeReaderProvider, PlainJSONReader
    return FallbackReader(PlainJSONReader(FakeReaderProvider(known, invalid)), 5.0)


def _ask(q: str, reader: Any = None, **kw: Any):
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask, golden_sql
    from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider
    return ask(q, DB, FakeSQLProvider(extra=golden_sql(DB)), FactsFakeProvider(),
               options=AskOptions(reader=reader, **kw))


# --- the chat path ----------------------------------------------------------------------------

@needs_db
def test_a_question_the_matcher_refuses_is_answered_with_a_checked_reading() -> None:
    today = _ask(TAKINGS)
    assert today.status == "not_understood"
    a = _ask(TAKINGS, _reader({TAKINGS: TAKINGS_READ}))
    assert a.status == "answered", a.text
    assert a.model == "code/sql_compile" and "'Canada'" in a.sql
    assert a.understood[0]["source"] == "model reading, checked"
    assert a.reader["outcome"] == "answered" and a.reader["request"]["metric"] == "total_sales"
    golden = _ask("What were sales in Canada last month?")   # the same reading, in our words
    assert a.rows == golden.rows and a.time_range == golden.time_range


@needs_db
def test_bottom_n_compiles_to_an_ascending_limit() -> None:
    a = _ask(BOTTOM, _reader({BOTTOM: BOTTOM_READ}))
    assert a.status == "answered", a.text
    assert "ORDER BY 2 ASC LIMIT 3" in a.sql and len(a.rows) == 3
    values = [r[-1] for r in a.rows]
    assert values == sorted(values)


@needs_db
@pytest.mark.parametrize("reader_kind", ["none", "invalid", "raises", "slow", "refuses"])
def test_a_failing_reader_gives_todays_answer(reader_kind: str) -> None:
    from agentic_reporting.agents.sales_chat.fallback import FallbackReader
    from agentic_reporting.agents.sales_chat.reader import Reading
    today = _ask(TAKINGS)

    class Raises:
        model = "broken"

        def read(self, q: str) -> Reading:
            raise RuntimeError("ThrottlingException")

    class Slow:
        model = "slow"

        def read(self, q: str) -> Reading:
            time.sleep(0.5)
            return Reading(TAKINGS_READ, "slow")

    reader = {"none": None, "invalid": _reader(invalid={TAKINGS}),
              "raises": FallbackReader(Raises(), 5.0), "slow": FallbackReader(Slow(), 0.05),
              "refuses": _reader({})}[reader_kind]
    a = _ask(TAKINGS, reader)
    assert (a.status, a.text) == (today.status, today.text)
    if reader is not None:
        assert a.reader["outcome"] == {"invalid": "invalid", "raises": "error", "slow": "error",
                                       "refuses": "refuse"}[reader_kind]
    if reader_kind == "slow":
        assert "timeout" in a.reader["error"]


# --- the column of a value -----------------------------------------------------------------------

PACIFIC = "What were the takings in the Pacific in 2013?"
REGION = "DimSalesTerritory.SalesTerritoryRegion"
GROUP = "DimSalesTerritory.SalesTerritoryGroup"


def _pacific_read(column: str, phrase: str = "pacific") -> ReadRequest:
    return ReadRequest(status="answer", metric="total_sales", time="2013",
                       filters=[Filter(column=column, phrase=phrase)])


@needs_db
def test_a_value_read_in_the_wrong_column_moves_to_its_only_column() -> None:
    answer = _ask(PACIFIC, _reader({PACIFIC: _pacific_read(REGION)}))
    assert answer.status == "answered", answer.text
    assert answer.reader["request"]["filters"] == [{"column": GROUP, "phrase": "pacific"}]
    assert "SalesTerritoryGroup" in answer.sql and "'Pacific'" in answer.sql


@needs_db
@pytest.mark.parametrize("column, phrase", [
    ("DimSalesTerritory.SalesTerritoryCountry", "canada"),      # a value of its own column: kept
    (GROUP, "canada"),                                         # a country and a region: no guess
    (REGION, "atlantis"),                                      # no value at all
])
def test_a_column_is_never_guessed(column: str, phrase: str) -> None:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.reader import settle_columns
    request = _pacific_read(column, phrase)
    assert settle_columns(request, knowledge(DB)[1]) == request


# --- the direction of a ranking ------------------------------------------------------------------

@pytest.mark.parametrize("question, direction", [
    ("Which 5 states placed the most online orders in 2012?", "top"),
    ("Which 5 subcategories made the least online profit in 2013?", "bottom"),
    ("Top 7 worst colors for dealer units in 2012", None),          # both kinds of word
    ("Which 5 states had at least one online order in 2012?", None),
    ("Online orders by state in 2012", None),
])
def test_the_questions_words_give_the_ranking_direction(question: str, direction: str | None) -> None:
    from agentic_reporting.agents.sales_chat.metric_words import ranking_direction
    assert ranking_direction(question) == direction


@needs_db
def test_a_ranking_in_the_opposite_direction_fails_the_check() -> None:
    opposite = BOTTOM_READ.model_copy(update={"rank": Rank(order="top", n=3)})
    answer = _ask(BOTTOM, _reader({BOTTOM: opposite}))
    assert answer.status != "answered" and answer.reader["outcome"] == "failed_check"
    assert any("bottom" in problem for problem in answer.reader["problems"])


MOST = "Which 5 states placed the most online orders in 2012?"
LEAST = "Which 5 states placed the least online orders in 2012?"
SORT_WORDS_REPLY = ('{"status":"answer","reason":null,"metric":"internet_orders",'
                    '"group_by":["DimGeography.StateProvinceName"],"filters":[],"time":"2012",'
                    '"grain":null,"compare":null,"rank":{"order":"desc","limit":5}}')


def test_a_ranking_in_sort_words_is_read_when_the_question_agrees() -> None:
    provider = ScriptedProvider(SORT_WORDS_REPLY)
    reading = _scripted_reader(provider).read(MOST)
    assert reading.request.rank == Rank(order="top", n=5)
    assert (provider.calls, reading.respelled) == (1, True)


@pytest.mark.parametrize("question", [LEAST, "Show 5 states by online orders in 2012"])
def test_a_ranking_in_sort_words_is_not_read_unless_the_question_agrees(question: str) -> None:
    reading = _scripted_reader(ScriptedProvider(SORT_WORDS_REPLY, SORT_WORDS_REPLY)).read(question)
    assert reading.request is None and not reading.respelled


# --- an invalid reply is asked once more --------------------------------------------------------

NOT_A_REQUEST = '{"status":"answer","metric":"total_sales","rank":{"order":"desc","limit":5}}'


class ScriptedProvider:
    """A reader model that gives these replies in turn, each after ``seconds``."""

    name, model = "fake", "scripted"

    def __init__(self, *replies: str, seconds: float = 0.0) -> None:
        self.replies, self.seconds, self.calls = list(replies), seconds, 0

    def complete(self, **request: Any) -> Any:
        from agentic_reporting.core.providers.base import LLMResponse
        time.sleep(self.seconds)
        text = self.replies[self.calls]
        self.calls += 1
        return LLMResponse(text=text, provider=self.name, model=self.model, input_tokens=300,
                           output_tokens=50, cost_usd=0.00002, structured_mode="none", latency_ms=900)


def _scripted_reader(provider: ScriptedProvider, timeout_s: float = 5.0) -> Any:
    from agentic_reporting.agents.sales_chat.fallback import FallbackReader
    from agentic_reporting.agents.sales_chat.plain_json import PlainJSONReader
    return FallbackReader(PlainJSONReader(provider), timeout_s)


def test_an_invalid_reply_is_asked_once_more_and_both_calls_are_counted() -> None:
    provider = ScriptedProvider(NOT_A_REQUEST, TAKINGS_READ.to_json())
    reading = _scripted_reader(provider).read(TAKINGS)
    assert reading.request == TAKINGS_READ and reading.error is None
    assert (provider.calls, reading.api_calls) == (2, 2)
    assert (reading.input_tokens, reading.output_tokens, reading.latency_ms) == (600, 100, 1800)
    assert reading.cost_usd == pytest.approx(0.00004)


def test_a_second_invalid_reply_is_the_end() -> None:
    provider = ScriptedProvider(NOT_A_REQUEST, NOT_A_REQUEST, TAKINGS_READ.to_json())
    reading = _scripted_reader(provider).read(TAKINGS)
    assert reading.request is None and reading.error.startswith("invalid output")
    assert (provider.calls, reading.api_calls) == (2, 2)


@needs_db
@pytest.mark.parametrize("request_read, outcome", [
    (ReadRequest(status="refuse", reason="out_of_scope"), "refuse"),
    (ReadRequest(status="ask_back", reason="no_metric"), "ask_back"),
    (TAKINGS_READ.model_copy(update={"filters": []}), "failed_check"),
])
def test_a_valid_reply_is_never_asked_again(request_read: ReadRequest, outcome: str) -> None:
    provider = ScriptedProvider(request_read.to_json(), TAKINGS_READ.to_json())
    answer = _ask(TAKINGS, _scripted_reader(provider))
    assert (answer.reader["outcome"], provider.calls) == (outcome, 1)


@needs_db
def test_the_time_limit_covers_both_calls() -> None:
    today = _ask(TAKINGS)
    provider = ScriptedProvider(NOT_A_REQUEST, TAKINGS_READ.to_json(), seconds=0.3)
    answer = _ask(TAKINGS, _scripted_reader(provider, timeout_s=0.45))
    assert (answer.status, answer.text) == (today.status, today.text)
    assert answer.reader["outcome"] == "error" and "timeout" in answer.reader["error"]


@needs_db
def test_a_reading_that_drops_a_value_fails_the_check() -> None:
    dropped = TAKINGS_READ.model_copy(update={"filters": []})
    a = _ask(TAKINGS, _reader({TAKINGS: dropped}))
    assert a.status == "not_understood"
    assert a.reader["outcome"] == "failed_check"
    assert any("canada" in p.lower() for p in a.reader["problems"])


@needs_db
@pytest.mark.parametrize("change, problem", [
    ({"metric": "net_revenue"}, "not governed"),
    ({"time": "this year"}, "time"),
    ({"group_by": ["DimReseller.BusinessType"], "metric": "internet_sales"}, "joined"),
    ({"filters": [Filter(column="DimSalesTerritory.SalesTerritoryRegion", phrase="france")]},
     "not in the question"),
    ({"group_by": ["DimProduct.ProductKey"]}, "key"),
])
def test_each_check_refuses_a_wrong_reading(change: dict, problem: str) -> None:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.reader import check_request
    g, idx = knowledge(DB)
    bad = ReadRequest.model_validate({**TAKINGS_READ.model_dump(), **{
        k: [f.model_dump() if isinstance(f, Filter) else f for f in v] if isinstance(v, list)
        else v for k, v in change.items()}})
    assert check_request(TAKINGS, TAKINGS_READ, g, idx) == []
    probs = check_request(TAKINGS, bad, g, idx)
    assert probs and any(problem in p for p in probs), probs


@needs_db
def test_the_reader_is_not_asked_when_the_matcher_understands() -> None:
    calls: list[str] = []

    class Spy:
        model = "spy"

        def read(self, q: str) -> Any:
            calls.append(q)
            raise AssertionError("not expected")

    a = _ask("What were sales in Canada last month?", Spy())
    b = _ask(TAKINGS, Spy(), metric="total_sales")       # the user chose the metric
    assert a.status == "answered" and a.reader is None
    assert b.reader is None and calls == []


@needs_db
def test_a_metric_tie_asks_the_reader_and_keeps_the_matcher_on_failure() -> None:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.data.schema_graph import link
    # Two metric words, neither inside a column's name: a real tie. ("Profit by sales
    # territory country" was the old example; code reads that one itself since ADR-0034.)
    q = "Profit on sales by country in 2013"
    g, _ = knowledge(DB)
    assert link(q, g).metric_ties == ["total_gross_margin"]
    read = ReadRequest(status="answer", metric="total_gross_margin", time="2013",
                       group_by=["DimSalesTerritory.SalesTerritoryCountry"])
    a = _ask(q, _reader({q: read}))
    assert a.status == "answered" and a.metric["name"] == "total_gross_margin"
    assert a.reader["outcome"] == "answered"


@needs_db
def test_the_reading_is_in_the_audit_line(tmp_path: Path) -> None:
    import json
    audit = tmp_path / "audit.jsonl"
    _ask(TAKINGS, _reader({TAKINGS: TAKINGS_READ}), audit=audit)
    rec = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["reader"]["outcome"] == "answered"
    assert rec["reader"]["request"]["metric"] == "total_sales"


# --- configuration and providers ----------------------------------------------------------------

def test_reader_from_env() -> None:
    from agentic_reporting.agents.sales_chat.reader import reader_from_env
    from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
    from agentic_reporting.core.providers.openai_compat_provider import OpenAICompatProvider
    assert reader_from_env({}) is None and reader_from_env({"READER_MODEL_ID": " "}) is None
    arn = "arn:aws:bedrock:us-east-1:224348101366:custom-model-deployment/abc123"
    r = reader_from_env({"READER_MODEL_ID": arn, "READER_TIMEOUT_S": "2"})
    p = r.inner.provider
    assert isinstance(p, BedrockConverseProvider)
    assert (p.model, p.region, r.timeout_s) == (arn, "us-east-1", 2.0)
    v = reader_from_env({"READER_MODEL_ID": "reader", "READER_URL": "http://10.41.0.5:8000"})
    assert isinstance(v.inner.provider, OpenAICompatProvider)
    assert reader_from_env({"READER_MODEL_ID": "fake"}).model == "fake/fake-reader"


def test_a_custom_deployment_is_priced_as_nova_micro() -> None:
    from agentic_reporting.core.providers import pricing
    arn = "arn:aws:bedrock:us-east-1:224348101366:custom-model-deployment/abc123"
    assert pricing.estimate_cost(arn, 1_000_000, 1_000_000) == pytest.approx(0.175)


def test_converse_records_calls_and_latency() -> None:
    from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider

    class Client:
        def converse(self, **kw: Any) -> dict:
            return {"output": {"message": {"content": [{"text": '{"status":"refuse"}'}]}},
                    "usage": {"inputTokens": 120, "outputTokens": 9}}

    p = BedrockConverseProvider(model="amazon.nova-micro-v1:0", client=Client())
    r = p.complete(system="s", messages=[{"role": "user", "content": "q"}], max_tokens=50)
    assert r.api_calls == 1 and r.latency_ms >= 0 and r.input_tokens == 120


def test_openai_compat_provider_request_and_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.core.providers.openai_compat_provider import OpenAICompatProvider
    sent: dict[str, Any] = {}

    def post(self: Any, payload: dict) -> dict:
        sent.update(payload)
        return {"choices": [{"message": {"content": TAKINGS_READ.to_json()}}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 40}}

    monkeypatch.setattr(OpenAICompatProvider, "_post", post)
    p = OpenAICompatProvider("http://h:8000/", "reader")
    r = p.complete(system="sys", messages=[{"role": "user", "content": TAKINGS}],
                   max_tokens=200, schema=ReadRequest)
    assert r.parsed == TAKINGS_READ and (r.input_tokens, r.output_tokens) == (150, 40)
    assert sent["temperature"] == 0 and sent["response_format"]["type"] == "json_schema"
    assert sent["messages"][0] == {"role": "system", "content": "sys"}


def test_the_product_never_imports_finetuning() -> None:
    import ast
    for f in (ROOT / "agentic_reporting").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("finetuning"):
                raise AssertionError(f"{f} imports {node.module}")


def test_terraform_switch_defaults_off() -> None:
    tf = (ROOT / "infra" / "modules" / "app" / "reader.tf").read_text(encoding="utf-8")
    assert 'default     = ""' in tf and "READER_MODEL_ID" in tf
    boundary = (ROOT / "infra" / "bootstrap" / "boundary.json.tftpl").read_text(encoding="utf-8")
    assert "custom-model-deployment/*" in boundary
