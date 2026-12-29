"""The evals' switch for recorded replies: off without ``REPLY_STORE``, one session per run with it."""

from __future__ import annotations

import pytest

from agentic_reporting.core.providers.testing import FakeProvider
from eval import recorded


def ask(provider) -> str:
    return provider.complete(system="s", messages=[{"role": "user", "content": "q"}], max_tokens=5).text


@pytest.fixture
def reply_store(tmp_path, monkeypatch):
    monkeypatch.setenv("REPLY_STORE", (tmp_path / "replies").as_uri())


def test_without_a_store_the_provider_is_untouched_and_nothing_is_printed(monkeypatch, capsys):
    monkeypatch.delenv("REPLY_STORE", raising=False)
    model = FakeProvider(["one"])

    def main() -> int:
        assert recorded.wrap(model) is model
        return 3

    assert recorded.run(main) == 3
    assert capsys.readouterr().out == ""


def test_a_second_run_reads_the_reply_back_and_says_so(reply_store, capsys):
    model = FakeProvider(["one"])              # one scripted reply: a second paid call would fail

    def main() -> int:
        assert ask(recorded.wrap(model)) == "one"
        return 0

    recorded.run(main)
    assert "0 read back, 1 asked" in capsys.readouterr().out
    recorded.run(main)
    assert "1 read back, 0 asked" in capsys.readouterr().out


def test_the_report_line_comes_also_when_the_eval_stops_with_an_error(reply_store, capsys):
    def main() -> int:
        ask(recorded.wrap(FakeProvider(["one"])))
        raise SystemExit(2)

    with pytest.raises(SystemExit):
        recorded.run(main)
    assert "1 asked" in capsys.readouterr().out
    model = FakeProvider(["two"])
    assert recorded.wrap(model) is model       # the session ended with its run


def test_a_run_that_wraps_nothing_prints_nothing(reply_store, capsys):
    assert recorded.run(lambda: 0) == 0
    assert capsys.readouterr().out == ""




def test_every_listed_eval_wraps_its_real_provider(reply_store, monkeypatch):
    """The evals the release gate may run: their real provider comes back wrapped."""
    from agentic_reporting.core.providers import router
    from agentic_reporting.core.recorded_replies import RecordingProvider
    from eval import (
        chat_eval,
        chat_threads_eval,
        cypher_eval,
        demand_agent_eval,
        forecast_chat_eval,
        ingest_eval,
        rag_eval,
    )
    monkeypatch.setattr(router, "get_provider", lambda *_, **__: FakeProvider([]))
    monkeypatch.setattr("agentic_reporting.core.providers.get_provider", lambda *_, **__: FakeProvider([]))
    chat = chat_eval.parse_args(["--provider", "bedrock-converse"])
    ingest = ingest_eval.build_parser().parse_args(["--vision", "m"])
    rag = type("Args", (), {"fake": False, "model": None, "provider": "x", "embedder": "fake"})

    def main() -> int:
        made = [chat_eval.make_providers(chat, [])[0], chat_threads_eval.real_provider(chat),
                forecast_chat_eval.real_provider("x", None), rag_eval._models(rag)[0],
                demand_agent_eval.real_note_model("x", "m"), ingest_eval.providers(ingest),
                cypher_eval.real_writer("x", "m")]
        assert [type(provider) for provider in made] == [RecordingProvider] * 7
        return 0

    assert recorded.run(main) == 0
