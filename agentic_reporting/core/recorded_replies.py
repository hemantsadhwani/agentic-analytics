"""Recorded replies: a real model call is paid once; the same call later is read back and costs nothing.

    session = RecordedReplies(open_recordings())       # or mode="read_only"
    writer = session.wrap(get_provider("bedrock-converse"))
    ...                                                # run the eval with ``writer``
    print(session.report())
    # recorded replies: 28 read back, 2 asked, $0.0061 saved

**For evals and the release gate only.** A recording must never hold what a person typed into the
product, so ``RecordedReplies`` refuses to start inside a deployed function, and it keeps no prompt:
only the reply, under a hash.

* **What is the same call.** The provider and model, every word of the prompt, the token limit, and the
  wanted type or the tools. One changed letter is a new call. Raise ``FORMAT`` when a provider changes how
  it sends a request (the temperature, the form of a tool): the old recordings then no longer count.
* **What a caller sees.** Exactly what the wrapped provider gave, its cost and time too, so an eval prints
  the same numbers. ``report()`` says what was not paid again.
* **What it cannot measure.** Asking the same question three times gives the first reply three times.
  Use ``mode="off"`` to see how much a model's replies differ.
* **Modes.** ``record``: read, else ask and keep. ``read_only``: a call nobody recorded stops the run,
  which proves that the run paid no model. ``off``: the provider as it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, get_args

from pydantic import ValidationError

from agentic_reporting.core.providers import pricing
from agentic_reporting.core.providers.base import REPAIR_TEMPLATE, LLMResponse, ToolChoice
from agentic_reporting.core.recordings import Outcome, Recordings, open_recordings, pack, unpack

__all__ = ["Mode", "NotRecorded", "RecordedReplies", "RecordingProvider", "RepliesReport", "open_recordings"]

Mode = Literal["record", "read_only", "off"]
FORMAT = 1
DEPLOYED = ("AWS_LAMBDA_FUNCTION_NAME", "AR_ENV")      # set only where the product runs
log = logging.getLogger(__name__)
_writing = threading.Lock()                            # two threads must not write one local file at once


class NotRecorded(SystemExit):
    """``read_only`` met a call nobody recorded. It ends the run: callers that catch ``Exception``
    would go on without the model, and the eval would measure something else."""


@dataclass(frozen=True)
class RepliesReport:
    """What a session read back, what it had to ask, and the list price of what it read back."""

    hits: int
    misses: int
    saved_usd: float

    def __str__(self) -> str:
        return f"recorded replies: {self.hits} read back, {self.misses} asked, ${self.saved_usd:.4f} saved"


class RecordedReplies:
    """One run's recordings and its count. Wrap every provider of the run with the same one."""

    def __init__(self, recordings: Recordings, mode: Mode = "record") -> None:
        if mode not in get_args(Mode):
            raise ValueError(f"unknown mode {mode!r}; valid: {', '.join(get_args(Mode))}")
        if any(os.environ.get(name) for name in DEPLOYED):
            raise RuntimeError("recorded replies are for tests: they never run inside the deployed product")
        self.recordings, self.mode = recordings, mode
        self._hits, self._misses, self._saved_usd = 0, 0, 0.0
        self._counting = threading.Lock()

    def wrap(self, provider: Any) -> Any:
        """``provider`` with its calls recorded and read back; the provider itself when the mode is off."""
        return provider if self.mode == "off" else RecordingProvider(provider, self)

    def report(self) -> RepliesReport:
        """The count so far, over every provider of this session."""
        with self._counting:
            return RepliesReport(self._hits, self._misses, self._saved_usd)

    def outcome(self, key: str, schema: Any, ask: Callable[[], Outcome]) -> Outcome:
        """What the call with this ``key`` gave: read back, or asked now and kept."""
        kept = self._read(key, schema)
        if kept is not None:
            self._count(hits=1, saved_usd=_price(kept))
            return kept
        self._count(misses=1)
        if self.mode == "read_only":
            raise NotRecorded(f"read_only: no recording {key} for this call. No model was asked. "
                              "Run once with mode 'record'.")
        return ask()

    def keep(self, key: str, schema: Any, outcome: Outcome) -> None:
        """Record what the model gave, unless it would come back different."""
        data = pack(outcome, schema)
        if data is None:
            log.warning("recorded replies: call %s is not recorded: it would not come back the same", key)
            return
        with _writing:
            self.recordings.put(key, data, "application/json")

    def _read(self, key: str, schema: Any) -> Outcome | None:
        """The recording, or None when there is none that still fits."""
        data = self.recordings.get(key)
        if data is None:
            return None
        try:
            return unpack(data, schema)
        except ValidationError:                        # a rule of the type changed since: ask again
            return None

    def _count(self, hits: int = 0, misses: int = 0, saved_usd: float = 0.0) -> None:
        with self._counting:
            self._hits += hits
            self._misses += misses
            self._saved_usd += saved_usd


class RecordingProvider:
    """A provider whose calls go through a ``RecordedReplies``. Callers see no difference."""

    def __init__(self, provider: Any, session: RecordedReplies) -> None:
        self.provider, self.session = provider, session

    @property
    def name(self) -> str:
        """The wrapped provider's name."""
        return self.provider.name

    @property
    def model(self) -> str:
        """The wrapped provider's model."""
        return self.provider.model

    def __getattr__(self, item: str) -> Any:
        """Anything else a caller reads. ``pick_tool`` is there only when the provider has its own."""
        found = getattr(self.__dict__["provider"], item)
        if item != "pick_tool":
            return found
        return lambda **call: self._through("pick_tool", found, call)

    def complete(self, **call: Any) -> LLMResponse:
        """One model call, as ``providers.base.Provider`` defines it."""
        return self._through("complete", self.provider.complete, call)

    def _through(self, method: str, send: Callable[..., Any], call: dict[str, Any]) -> Any:
        schema = call.get("schema")
        key = _key(method, self.provider, call)

        def ask() -> Outcome:
            try:
                outcome: Outcome = send(**call)
            except ValidationError as error:           # paid too: the reply did not fit, twice
                outcome = error
            if _is_from(outcome, self.model):
                self.session.keep(key, schema, outcome)
            return outcome

        outcome = self.session.outcome(key, schema, ask)
        if isinstance(outcome, ValidationError):
            raise outcome
        return outcome


def _key(method: str, provider: Any, call: dict[str, Any]) -> str:
    """The recording's file name: a hash of everything that shapes the reply.

    Nothing is sorted: a model reads the fields of a type in their order, so the order counts."""
    schema = call.get("schema")
    asked = {"format": FORMAT, "method": method, "provider": provider.name, "model": provider.model,
             "system": call["system"], "messages": call["messages"], "max_tokens": call["max_tokens"],
             "schema": schema.model_json_schema() if schema else None, "tools": call.get("tools"),
             "repair": REPAIR_TEMPLATE if schema else None}
    return hashlib.sha256(json.dumps(asked).encode("utf-8")).hexdigest() + ".json"


def _is_from(outcome: Outcome, model: str) -> bool:
    """False when a backup model answered: its reply must not be kept as the main model's."""
    return isinstance(outcome, ValidationError) or outcome.model == model


def _price(outcome: Outcome) -> float:
    """The list price of a reply. A reply that did not fit its type names no tokens, so it counts 0."""
    if isinstance(outcome, ValidationError):
        return 0.0
    if not pricing.has_price(outcome.model):           # the offline fakes
        return outcome.cost_usd
    if isinstance(outcome, ToolChoice):
        return pricing.estimate_cost(outcome.model, outcome.input_tokens, outcome.output_tokens)
    return pricing.estimate_cost(outcome.model, outcome.input_tokens, outcome.output_tokens,
                                 outcome.cache_read_tokens, outcome.cache_write_tokens)
