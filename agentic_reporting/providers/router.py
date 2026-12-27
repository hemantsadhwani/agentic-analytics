"""Pick a provider from the environment: ``LLM_PROVIDER`` and ``LLM_MODEL``.

Resolution order for the provider name:

1. the explicit ``name`` argument (the CLI's ``--provider``);
2. ``$LLM_PROVIDER``;
3. ``anthropic`` if ``$ANTHROPIC_API_KEY`` is set;
4. otherwise ``fake`` (the offline ``FactsFakeProvider``), with one warning saying so
   (on stderr as one line when the process has not set up logging).

The fallback means a fresh clone runs end to end with no key and no network.
"""

from __future__ import annotations

import logging
import os

from agentic_reporting import tracing
from agentic_reporting.providers.base import Provider

PROVIDERS = ("fake", "anthropic", "bedrock", "bedrock-converse", "ollama")
FALLBACK_NOTE = ("note: no LLM_PROVIDER and no ANTHROPIC_API_KEY set; using the offline "
                 "'fake' provider (deterministic, $0, no network)")
log = logging.getLogger(__name__)


def resolve_name(name: str | None = None, *, announce: bool = True) -> str:
    """The provider name to use, applying the fallback above."""
    chosen = (name or os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if chosen:
        return chosen
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if announce:
        log.warning(FALLBACK_NOTE)
    return "fake"


def get_provider(name: str | None = None, model: str | None = None) -> Provider:
    """Build the provider named by ``name`` / ``$LLM_PROVIDER`` (see the module docstring).

    ``model`` (or ``$LLM_MODEL``) overrides the provider's default model. No network
    call happens here; credentials are checked on the first ``complete``. When tracing
    is on, the provider comes back wrapped so every call is a span (``tracing``, ADR-0037).
    With ``$BACKUP_MODEL`` set, a Bedrock model that cannot answer hands over (``backup.py``).
    """
    chosen = resolve_name(name)
    provider = _build(chosen, model or os.environ.get("LLM_MODEL") or None)
    backup = os.environ.get("BACKUP_MODEL")
    if chosen == "bedrock-converse" and backup and backup != provider.model:
        return _with_backup(provider.model, backup)
    return tracing.wrap(provider)   # a no-op unless tracing is on


def _with_backup(model: str, backup: str) -> Provider:
    """``model`` with ``backup`` behind it: one try each, and a span for each call."""
    from agentic_reporting.providers.backup import BackupProvider
    from agentic_reporting.providers.converse_provider import BedrockConverseProvider
    first, second = (tracing.wrap(BedrockConverseProvider(model=m, attempts=1)) for m in (model, backup))
    return BackupProvider(first, second)


def _build(chosen: str, model: str | None) -> Provider:
    if chosen == "fake":
        from agentic_reporting.providers.fake import FactsFakeProvider
        return FactsFakeProvider()
    if chosen == "anthropic":
        from agentic_reporting.providers.anthropic_provider import AnthropicProvider
        return AnthropicProvider(model=model)
    if chosen == "bedrock":
        from agentic_reporting.providers.bedrock_provider import BedrockProvider
        return BedrockProvider(model=model)
    if chosen == "bedrock-converse":
        from agentic_reporting.providers.converse_provider import BedrockConverseProvider
        return BedrockConverseProvider(model=model)
    if chosen == "ollama":
        from agentic_reporting.providers.ollama_provider import OllamaProvider
        return OllamaProvider(model=model)
    raise ValueError(f"unknown LLM provider {chosen!r}; valid: {', '.join(PROVIDERS)}")
