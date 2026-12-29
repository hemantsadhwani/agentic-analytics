"""Prompts are files: ``agents/<agent>/prompts/<name>.md``.

    WRITER = prompts.load("sales_chat", "answer")      # at the top of a module, read once
    provider.complete(system=WRITER.text, ...)
    system = prompts.fill(WRITER, max_words=60)        # a prompt with {placeholders}
    WRITER.ref                                         # its name and hash, for the trace

Load a prompt at the top of the module that uses it. A missing file then stops the service when it
starts, not at a person's first question.

The hash says which words the model got. It is the same on Windows and Linux, because line endings
are made equal first. The line break at the end of a file counts for the hash, but the model never sees it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEPARATE_AGENTS = ("demand_agent",)      # deployed on their own, so they keep a folder at the top of the repo
HASH_LENGTH = 12
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


class PromptError(ValueError):
    """A prompt file is missing or empty, or its placeholders and the given values do not match."""


@dataclass(frozen=True)
class PromptRef:
    """Which prompt a model call used: what a trace and a feedback record keep."""

    name: str
    hash: str


@dataclass(frozen=True)
class Prompt:
    """One prompt file: its words, and the hash of the file they came from."""

    agent: str
    name: str
    hash: str
    text: str

    @property
    def ref(self) -> PromptRef:
        """The name and the hash, without the words."""
        return PromptRef(name=self.name, hash=self.hash)


def short_hash(data: bytes) -> str:
    """A short hash of a text file, the same for Windows and Linux line endings."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:HASH_LENGTH]


def agent_folder(agent: str, root: Path | None = None) -> Path:
    """The folder that holds one agent's ``agent.yaml``, ``prompts/`` and ``evals/``."""
    root = root or ROOT
    if agent in SEPARATE_AGENTS:
        return root / agent
    return root / "agentic_reporting" / "agents" / agent


def read_prompt(folder: Path, name: str) -> Prompt:
    """Read one prompt of the agent in ``folder``, straight from the file."""
    if not _NAME.fullmatch(name):
        raise PromptError(f"not a prompt name: {name!r} (small letters, digits and _ only)")
    path = folder / "prompts" / f"{name}.md"
    if not path.is_file():
        raise PromptError(f"agent {folder.name}: the prompt file {path} is missing")
    data = path.read_bytes()
    text = data.decode("utf-8").replace("\r\n", "\n").rstrip("\n")
    if not text.strip():
        raise PromptError(f"agent {folder.name}: the prompt file {path} is empty")
    return Prompt(agent=folder.name, name=name, hash=short_hash(data), text=text)


@cache
def load(agent: str, name: str) -> Prompt:
    """One prompt of one agent, read once per process."""
    return read_prompt(agent_folder(agent), name)


def fill(prompt: Prompt, /, **values: object) -> str:
    """The prompt's text with every ``{placeholder}`` filled; refuses a missing or an unknown one."""
    wanted = set(_PLACEHOLDER.findall(prompt.text))
    missing = sorted(wanted - set(values))
    unknown = sorted(set(values) - wanted)
    if missing:
        raise PromptError(f"prompt {prompt.agent}/{prompt.name}: no value for {missing}")
    if unknown:
        raise PromptError(f"prompt {prompt.agent}/{prompt.name}: it has no placeholder {unknown}")
    return _PLACEHOLDER.sub(lambda found: str(values[found.group(1)]), prompt.text)
