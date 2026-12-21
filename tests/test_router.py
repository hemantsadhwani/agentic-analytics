"""Provider selection: explicit name, $LLM_PROVIDER, key present, else the offline fake."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from agentic_reporting.providers import get_provider
from agentic_reporting.providers.fake import FactsFakeProvider
from agentic_reporting.providers.router import FALLBACK_NOTE, resolve_name


def test_no_key_no_env_falls_back_to_fake_with_one_warning(caplog):
    with caplog.at_level("WARNING", logger="agentic_reporting.providers.router"):
        assert isinstance(get_provider(), FactsFakeProvider)
    notes = [r for r in caplog.records if "offline 'fake' provider" in r.getMessage()]
    assert len(notes) == 1 and notes[0].levelname == "WARNING"


def test_a_fresh_process_prints_the_note_as_one_line_on_stderr():
    """No logging set up (a plain script): Python writes the warning to stderr as it is."""
    env = {k: v for k, v in os.environ.items() if k not in ("LLM_PROVIDER", "ANTHROPIC_API_KEY")}
    code = "from agentic_reporting.providers.router import resolve_name; print(resolve_name())"
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                          check=True)
    assert done.stdout == "fake\n"
    assert done.stderr == FALLBACK_NOTE + "\n"


def test_env_and_key_resolution(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    assert resolve_name() == "anthropic"
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert resolve_name() == "ollama"
    assert resolve_name("bedrock") == "bedrock"


def test_unknown_provider_raises():
    with pytest.raises(ValueError, match="unknown LLM provider"):
        get_provider("gpt")
