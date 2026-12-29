"""Prompts are files: the same text and hash on every machine, and a mistake stops the start."""

from __future__ import annotations

import pytest

from agentic_reporting.core import prompts


def write_prompt(root, agent: str, name: str, data: bytes):
    """One prompt file of ``agent`` under the repo root ``root``."""
    folder = prompts.agent_folder(agent, root) / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_bytes(data)
    return folder.parent


def test_the_hash_and_the_text_are_the_same_with_windows_and_linux_line_endings(tmp_path):
    linux_folder = write_prompt(tmp_path / "linux", "action", "ticket", b"Line one\nLine two\n")
    windows_folder = write_prompt(tmp_path / "windows", "action", "ticket", b"Line one\r\nLine two\r\n")
    linux = prompts.read_prompt(linux_folder, "ticket")
    windows = prompts.read_prompt(windows_folder, "ticket")
    assert linux == windows
    assert linux.text == "Line one\nLine two"


def test_one_changed_letter_changes_the_hash(tmp_path):
    before = prompts.read_prompt(write_prompt(tmp_path, "action", "ticket", b"Write a title."), "ticket")
    after = prompts.read_prompt(write_prompt(tmp_path, "action", "ticket", b"Write a Title."), "ticket")
    assert before.hash != after.hash


def test_a_prompt_gives_its_name_and_hash_to_tracing(tmp_path):
    prompt = prompts.read_prompt(write_prompt(tmp_path, "action", "ticket", b"Write a title."), "ticket")
    assert prompt.ref == prompts.PromptRef(name="ticket", hash=prompt.hash)
    assert prompt.agent == "action"


def test_a_missing_prompt_names_the_file_that_is_missing(tmp_path):
    folder = write_prompt(tmp_path, "action", "ticket", b"Write a title.")
    with pytest.raises(prompts.PromptError, match=r"action.*no_such.*\.md"):
        prompts.read_prompt(folder, "no_such")


def test_an_empty_prompt_is_refused(tmp_path):
    folder = write_prompt(tmp_path, "action", "ticket", b" \n")
    with pytest.raises(prompts.PromptError, match="empty"):
        prompts.read_prompt(folder, "ticket")


@pytest.mark.parametrize("name", ["../secret", "a/b", "Ticket", ""])
def test_a_name_that_is_not_a_plain_word_is_refused(tmp_path, name):
    with pytest.raises(prompts.PromptError, match="name"):
        prompts.read_prompt(tmp_path, name)


def test_load_reads_a_file_once_per_process(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "ROOT", tmp_path)
    prompts.load.cache_clear()
    write_prompt(tmp_path, "action", "ticket", b"First text.")
    assert prompts.load("action", "ticket").text == "First text."
    write_prompt(tmp_path, "action", "ticket", b"Second text.")
    assert prompts.load("action", "ticket").text == "First text."
    prompts.load.cache_clear()


def test_the_demand_agent_keeps_its_own_folder():
    assert prompts.agent_folder("demand_agent") == prompts.ROOT / "demand_agent"
    assert prompts.load("demand_agent", "note").text.startswith("You write a short note")


def make(text: str) -> prompts.Prompt:
    return prompts.Prompt(agent="action", name="ticket", hash="abc", text=text)


def test_fill_puts_every_value_in_its_place():
    prompt = make('At most {max_words} words about {topic}. Reply {"text": "<title>"}')
    assert prompts.fill(prompt, max_words=12, topic="Bikes") == (
        'At most 12 words about Bikes. Reply {"text": "<title>"}')


def test_a_value_that_looks_like_a_placeholder_is_not_filled_again():
    prompt = make("About {topic}, {tone}.")
    assert prompts.fill(prompt, topic="{tone}", tone="plain") == "About {tone}, plain."


def test_a_placeholder_without_a_value_is_refused():
    with pytest.raises(prompts.PromptError, match="topic"):
        prompts.fill(make("About {topic}."))


def test_a_value_without_a_placeholder_is_refused():
    with pytest.raises(prompts.PromptError, match="tone"):
        prompts.fill(make("About {topic}."), topic="Bikes", tone="plain")
