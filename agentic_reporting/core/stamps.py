"""Which agent, which prompt and which release: what a model call's span says about itself.

    with tracing.using(WRITER):                      # around one model call
        provider.complete(system=WRITER.text, ...)
    with tracing.using(agent="investigation"):       # around calls that share another agent's step
        ...

The prompt names its owner, so the agent is given only when another agent runs that prompt: the
investigation's documents specialist uses the sales chat's prompt. A named agent then holds for
every call inside. The span gets the prompt's name and hash, never its words (ADR-0057).

A call without a span has no stamp either: ``agent_cards.CALLS_WITHOUT_STAMP`` lists them for the page.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar

from agentic_reporting.core.prompts import Prompt
from agentic_reporting.core.release_record import current_release

# OpenTelemetry GenAI names, then ours (the conventions have no name for them).
AGENT_NAME = "gen_ai.agent.name"
PROMPT_NAME = "gen_ai.prompt.name"
PROMPT_HASH = "aref.prompt_hash"
RELEASE = "aref.release"

_PROMPT: ContextVar[Prompt | None] = ContextVar("agentic_reporting_prompt", default=None)
_AGENT: ContextVar[str | None] = ContextVar("agentic_reporting_agent", default=None)


@contextlib.contextmanager
def using(prompt: Prompt | None = None, *, agent: str | None = None) -> Iterator[None]:
    """Stamp the model calls inside with ``prompt`` and ``agent``; what is left out stays as it was."""
    prompt_before = _PROMPT.set(prompt or _PROMPT.get())
    agent_before = _AGENT.set(agent or _AGENT.get())
    try:
        yield
    finally:
        _PROMPT.reset(prompt_before)
        _AGENT.reset(agent_before)


def call_stamps() -> dict[str, str]:
    """The span attributes of a model call made now. A call outside ``using`` names only the release."""
    prompt = _PROMPT.get()
    stamps = {RELEASE: current_release()}
    if prompt is not None:
        stamps |= {PROMPT_NAME: prompt.name, PROMPT_HASH: prompt.hash}
    agent = _AGENT.get() or (prompt.agent if prompt else None)
    if agent:
        stamps[AGENT_NAME] = agent
    return stamps
