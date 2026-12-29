"""Recorded replies: a model call that was paid once is read back, exactly, and costs nothing again."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError, field_validator
from test_converse_provider import Stub, reply

from agentic_reporting.core.blobs import LocalBlobs, S3Blobs
from agentic_reporting.core.providers import pricing
from agentic_reporting.core.providers.base import Provider, ToolChoice, pick_tool
from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
from agentic_reporting.core.providers.testing import FakeProvider
from agentic_reporting.core.recorded_replies import NotRecorded, RecordedReplies, open_recordings

GEMMA = "google.gemma-3-12b-it"
TOOLS = [{"name": "get_forecast", "description": "One forecast.", "input_schema": {"type": "object"}}]


class Title(BaseModel):
    words: str

    @field_validator("words")
    @classmethod
    def _short(cls, words: str) -> str:
        if len(words) > 40:
            raise ValueError("too long")
        return words


class ToolModel(FakeProvider):
    """A fake with its own tool calling, like the Bedrock Converse provider."""

    def pick_tool(self, **call) -> ToolChoice:
        self.calls.append(call)
        return ToolChoice(tool="get_forecast", arguments={"level": "total"}, path="native",
                          provider=self.name, model=self.model, input_tokens=1000, output_tokens=100)


def ask(provider, system="Write a title.", **changes):
    """One model call with the arguments every caller gives."""
    call = {"system": system, "messages": [{"role": "user", "content": "Bikes fell."}], "max_tokens": 50}
    return provider.complete(**{**call, **changes})


@pytest.fixture
def store(tmp_path):
    return LocalBlobs(tmp_path / "recordings")


def test_the_same_call_twice_asks_the_model_once(store):
    model = FakeProvider(["Bikes fell in March"], model=GEMMA)
    first = ask(RecordedReplies(store).wrap(model))
    second = ask(RecordedReplies(store).wrap(model))
    assert second == first
    assert len(model.calls) == 1


@pytest.mark.parametrize("change", [
    {"system": "Write a title!"},
    {"messages": [{"role": "user", "content": "Bikes fell!"}]},
    {"max_tokens": 51},
    {"schema": Title},
])
def test_a_changed_call_asks_the_model_again(store, change):
    model = FakeProvider(["first", Title(words="second")], model=GEMMA)
    provider = RecordedReplies(store).wrap(model)
    ask(provider)
    ask(provider, **change)
    assert len(model.calls) == 2


def test_another_model_does_not_get_the_first_ones_reply(store):
    session = RecordedReplies(store)
    ask(session.wrap(FakeProvider(["from Gemma"], model=GEMMA)))
    assert ask(session.wrap(FakeProvider(["from DeepSeek"], model="deepseek.v3.2"))).text == "from DeepSeek"


def test_the_cache_switch_does_not_change_the_reply_so_it_is_no_miss(store):
    model = FakeProvider(["Bikes fell"], model=GEMMA)
    provider = RecordedReplies(store).wrap(model)
    ask(provider, cache_system=True)
    ask(provider, cache_system=False)
    assert len(model.calls) == 1


def test_a_structured_reply_comes_back_as_the_same_type(store):
    provider = RecordedReplies(store).wrap(FakeProvider([Title(words="Bikes fell")], model=GEMMA))
    ask(provider, schema=Title)
    assert ask(provider, schema=Title).parsed == Title(words="Bikes fell")


def test_a_reply_that_did_not_fit_its_type_fails_the_same_way_again(store):
    model = FakeProvider(["not json", "still not json"], model=GEMMA)
    provider = RecordedReplies(store).wrap(model)
    with pytest.raises(ValidationError) as first:
        ask(provider, schema=Title)
    with pytest.raises(ValidationError) as second:
        ask(provider, schema=Title)
    assert str(second.value) == str(first.value)          # the planner quotes this text in its next prompt
    assert model.round_trips == 2


def test_a_rule_of_our_own_that_failed_also_fails_the_same_way_again(store):
    too_long = f'{{"words": "{"x" * 41}"}}'
    provider = RecordedReplies(store).wrap(FakeProvider([too_long, too_long], model=GEMMA))
    with pytest.raises(ValidationError) as first:
        ask(provider, schema=Title)
    with pytest.raises(ValidationError) as second:
        ask(provider, schema=Title)
    assert str(second.value) == str(first.value)


def test_an_outage_is_not_recorded(store):
    model = FakeProvider([TimeoutError("busy"), "Bikes fell"], model=GEMMA)
    provider = RecordedReplies(store).wrap(model)
    with pytest.raises(TimeoutError):
        ask(provider)
    assert ask(provider).text == "Bikes fell"


def test_the_backup_models_reply_is_not_kept_as_the_main_models(store):
    class Switches(FakeProvider):
        def complete(self, **call):
            return super().complete(**call).model_copy(update={"model": "deepseek.v3.2"})
    model = Switches(["one", "two"], model=GEMMA)
    provider = RecordedReplies(store).wrap(model)
    assert [ask(provider).text, ask(provider).text] == ["one", "two"]


def test_read_only_gives_a_recorded_reply(store):
    ask(RecordedReplies(store).wrap(FakeProvider(["Bikes fell"], model=GEMMA)))
    never = FakeProvider([], model=GEMMA)
    assert ask(RecordedReplies(store, mode="read_only").wrap(never)).text == "Bikes fell"


def test_read_only_refuses_a_call_nobody_recorded(store):
    model = FakeProvider(["Bikes fell"], model=GEMMA)
    provider = RecordedReplies(store, mode="read_only").wrap(model)
    with pytest.raises(NotRecorded):
        ask(provider)
    assert model.calls == []


def test_a_refused_call_cannot_be_taken_for_a_model_failure(store):
    """Many callers catch ``Exception`` and go on without the model: the run must stop instead."""
    provider = RecordedReplies(store, mode="read_only").wrap(FakeProvider([], model=GEMMA))
    with pytest.raises(SystemExit):
        try:
            ask(provider)
        except Exception:  # noqa: BLE001  what those callers do
            pytest.fail("a caller could swallow the refusal")


def test_off_leaves_the_provider_alone(store):
    model = FakeProvider(["one", "two"], model=GEMMA)
    provider = RecordedReplies(store, mode="off").wrap(model)
    assert provider is model
    assert store.keys() == []


def test_an_unknown_mode_is_refused(store):
    with pytest.raises(ValueError, match="mode"):
        RecordedReplies(store, mode="rewind")


def test_the_report_adds_up_hits_misses_and_saved_dollars_over_every_provider(store):
    session = RecordedReplies(store)
    gemma = session.wrap(FakeProvider(["Bikes fell"], model=GEMMA))
    deepseek = session.wrap(FakeProvider(["Bikes fell a lot"], model="deepseek.v3.2"))
    replies = [ask(gemma), ask(gemma), ask(gemma), ask(deepseek), ask(deepseek)]
    paid_again = [replies[1], replies[2], replies[4]]
    saved = sum(pricing.estimate_cost(r.model, r.input_tokens, r.output_tokens) for r in paid_again)
    report = session.report()
    assert (report.hits, report.misses) == (3, 2)
    assert saved > 0
    assert report.saved_usd == pytest.approx(saved)
    assert str(report) == f"recorded replies: 3 read back, 2 asked, ${saved:.4f} saved"


def test_a_tool_pick_is_recorded_too(store):
    model = ToolModel([], model=GEMMA)
    session = RecordedReplies(store)
    provider = session.wrap(model)
    call = {"system": "Choose.", "messages": [{"role": "user", "content": "Next month?"}], "max_tokens": 50}
    first = pick_tool(provider, tools=TOOLS, **call)
    assert pick_tool(provider, tools=TOOLS, **call) == first
    assert len(model.calls) == 1
    assert session.report().saved_usd == pytest.approx(pricing.estimate_cost(GEMMA, 1000, 100))
    pick_tool(provider, tools=[{**TOOLS[0], "description": "A forecast."}], **call)
    assert len(model.calls) == 2


def test_a_model_without_its_own_tool_calling_still_takes_the_structured_path(store):
    provider = RecordedReplies(store).wrap(FakeProvider(['{"tool": "get_forecast"}'], model=GEMMA))
    picked = pick_tool(provider, system="Choose.", messages=[{"role": "user", "content": "Next month?"}],
                       tools=TOOLS, max_tokens=50)
    assert (picked.tool, picked.path) == ("get_forecast", "fake")


def test_it_works_around_the_provider_the_product_uses(store):
    client = Stub([reply(tool={"words": "Bikes fell"})])
    provider = RecordedReplies(store).wrap(BedrockConverseProvider(model=GEMMA, client=client))
    assert isinstance(provider, Provider)
    first = ask(provider, schema=Title)
    assert ask(provider, schema=Title) == first
    assert first.structured_mode == "native"
    assert len(client.calls) == 1


def test_a_recording_keeps_no_prompt_text(store):
    ask(RecordedReplies(store).wrap(FakeProvider(["Bikes fell"], model=GEMMA)), system="SECRET WORDS")
    [key] = store.keys()
    assert b"SECRET WORDS" not in store.get(key)


@pytest.mark.parametrize("variable", ["AWS_LAMBDA_FUNCTION_NAME", "AR_ENV"])
def test_it_refuses_to_run_inside_the_deployed_product(store, monkeypatch, variable):
    monkeypatch.setenv(variable, "aref-prod-service")
    with pytest.raises(RuntimeError, match="deployed"):
        RecordedReplies(store)


def test_recordings_live_in_a_folder_or_under_an_s3_prefix(tmp_path, monkeypatch):
    monkeypatch.setenv("BLOB_STORE", "s3://the-products-own-bucket")
    monkeypatch.delenv("REPLY_STORE", raising=False)
    monkeypatch.chdir(tmp_path)
    assert isinstance(open_recordings(), LocalBlobs)
    kept = open_recordings("s3://test-bucket/recordings/gate")
    assert isinstance(kept, S3Blobs)
    assert (kept.bucket, kept.prefix) == ("test-bucket", "recordings/gate/")
    with pytest.raises(ValueError, match="prefix"):
        open_recordings("s3://test-bucket")
