"""Optional Langfuse tracing (ADR-0009). Off unless the SDK is installed and keys are set.

What a trace shows when it is on:

* **Report run.** One trace per process step (the run to the gate; the resume after it),
  grouped into one Langfuse *session* per thread. A span per graph node; the number
  checker is a ``guardrail`` span. Every model call is a ``generation`` with the model,
  tokens and cost. Scores on the trace: ``numbers_checked``, ``unverified_numbers``,
  ``outcome`` (paused / published / rejected / stopped).
* **Chat question.** One trace per question: the model calls inside it, then the route,
  answer mode, tables and cost. Score: ``answered`` (1/0).

Rules:

* **Off by default.** On only when ``langfuse`` imports and both ``LANGFUSE_PUBLIC_KEY``
  and ``LANGFUSE_SECRET_KEY`` are set. ``LANGFUSE_BASE_URL`` picks the server (self-hosted
  Langfuse is the plan; the SDK defaults to Langfuse Cloud). ``AR_TRACING=off`` forces it off.
* **Fail open.** A tracing error is logged once and dropped. It never stops a report or an
  answer, and it never hides an error from the code being traced.
* **Content switch.** ``AR_TRACE_CONTENT=0`` sends no prompt, answer or SQL text: only names,
  timings, tokens, cost and scores.
* **Not the audit.** The hash-chained audit row stays the record of what was published.
  A trace is for debugging and dashboards, and it can be sampled or deleted.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from typing import Any

log = logging.getLogger(__name__)

_OFF = {"0", "off", "false", "no"}
_client: Any = None
_resolved = False
_warned = False


class _Null:
    """Stands in for an observation when tracing is off or failed: every call is a no-op."""

    def update(self, **_: Any) -> None:
        return None

    def score(self, **_: Any) -> None:
        return None

    def score_trace(self, **_: Any) -> None:
        return None


NULL = _Null()


def _warn(err: BaseException) -> None:
    global _warned
    if not _warned:
        log.warning("tracing error (dropped; the run continues): %s: %s",
                    type(err).__name__, err)
        _warned = True


def _quiet(fn: Any, **kw: Any) -> None:
    try:
        fn(**kw)
    except Exception as e:   # noqa: BLE001 - tracing must never break the traced code
        _warn(e)


def capture_content() -> bool:
    """False when ``AR_TRACE_CONTENT=0``: prompts, answers and SQL stay out of traces."""
    return os.environ.get("AR_TRACE_CONTENT", "1").strip().lower() not in _OFF


def _env_on() -> bool:
    if os.environ.get("AR_TRACING", "").strip().lower() in _OFF:
        return False
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def get_client() -> Any:
    """The Langfuse client, or ``None`` when tracing is off. Resolved once per process."""
    global _client, _resolved
    if _resolved:
        return _client
    _resolved = True
    if not _env_on():
        return None
    try:
        from langfuse import get_client as _lf_client
        _client = _lf_client()
    except Exception as e:   # noqa: BLE001 - SDK missing or misconfigured: run untraced
        _warn(e)
        _client = None
    return _client


def set_client(client: Any) -> None:
    """Use this client (tests build one with an in-memory exporter). ``None`` = off."""
    global _client, _resolved, _warned
    _client, _resolved, _warned = client, True, False


def reset() -> None:
    """Forget the resolved client, so the next call reads the environment again."""
    global _client, _resolved, _warned
    _client, _resolved, _warned = None, False, False


def enabled() -> bool:
    return get_client() is not None


def flush() -> None:
    """Send buffered spans now (short-lived processes: the CLI, a Lambda request)."""
    client = get_client()
    if client is not None:
        _quiet(client.flush)


class _Safe:
    """An observation whose calls cannot raise and that respects the content switch."""

    def __init__(self, obs: Any) -> None:
        self._obs = obs

    def update(self, **kw: Any) -> None:
        if not capture_content():
            kw.pop("input", None)
            kw.pop("output", None)
        _quiet(self._obs.update, **kw)

    def score(self, **kw: Any) -> None:
        _quiet(self._obs.score, **kw)

    def score_trace(self, **kw: Any) -> None:
        _quiet(self._obs.score_trace, **kw)


@contextlib.contextmanager
def observation(name: str, *, as_type: str = "span", **kw: Any) -> Iterator[Any]:
    """A child observation of whatever is current (or a root one). Yields a no-op when off.

    ``kw`` goes to ``start_as_current_observation`` (input, metadata, model, ...). An
    exception from the body is recorded on the observation and re-raised unchanged.
    """
    client = get_client()
    if client is None:
        yield NULL
        return
    if not capture_content():
        kw.pop("input", None)
        kw.pop("output", None)
    try:
        cm = client.start_as_current_observation(name=name, as_type=as_type, **kw)
        obs = cm.__enter__()
    except Exception as e:   # noqa: BLE001
        _warn(e)
        yield NULL
        return
    try:
        yield _Safe(obs)
    except BaseException as exc:
        with contextlib.suppress(Exception):
            obs.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:500])
        with contextlib.suppress(Exception):
            cm.__exit__(type(exc), exc, exc.__traceback__)
        raise
    else:
        with contextlib.suppress(Exception):
            cm.__exit__(None, None, None)


@contextlib.contextmanager
def trace(name: str, *, session_id: str | None = None, user_id: str | None = None,
          tags: list[str] | None = None, as_type: str = "agent", **kw: Any) -> Iterator[Any]:
    """A root observation; ``session_id`` / ``user_id`` / ``tags`` apply to the whole trace."""
    with observation(name, as_type=as_type, **kw) as root:
        attrs: contextlib.AbstractContextManager[Any] = contextlib.nullcontext()
        if root is not NULL and (session_id or user_id or tags):
            try:
                from langfuse import propagate_attributes
                attrs = propagate_attributes(session_id=session_id, user_id=user_id,
                                             tags=tags, trace_name=name)
            except Exception as e:   # noqa: BLE001
                _warn(e)
        with attrs:
            yield root


def traced_node(name: str, fn: Any, *, as_type: str = "span",
                summary: Any = None) -> Any:
    """Wrap a LangGraph node ``fn(state) -> update`` in a span. ``summary(update)`` picks the
    small part of the update worth showing (never the whole state)."""

    def node(state: Any) -> Any:
        with observation(name, as_type=as_type) as obs:
            out = fn(state)
            if summary is not None and obs is not NULL:
                try:
                    obs.update(output=summary(out))
                except Exception as e:   # noqa: BLE001
                    _warn(e)
            return out

    node.__name__ = getattr(fn, "__name__", name)
    return node


class TracedProvider:
    """A provider whose every ``complete`` call is a Langfuse generation.

    Records the model, tokens (input, output, cache read, cache write) and the cost the
    provider already computed, so the dashboard's cost is the same number the audit row has.
    """

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def model(self) -> str:
        return self.inner.model

    def __getattr__(self, item: str) -> Any:   # anything else the caller reads
        return getattr(self.inner, item)

    def complete(self, **kw: Any) -> Any:
        schema = kw.get("schema")
        label = getattr(schema, "__name__", None) or "text"
        with observation(
                f"llm.{label}", as_type="generation", model=self.model,
                input={"system": kw.get("system"), "messages": kw.get("messages")},
                model_parameters={"max_tokens": kw.get("max_tokens")},
                metadata={"provider": self.name, "schema": label}) as gen:
            resp = self.inner.complete(**kw)
            if gen is not NULL:
                parsed = getattr(resp, "parsed", None)
                out = parsed.model_dump() if hasattr(parsed, "model_dump") else resp.text
                gen.update(
                    output=out, model=resp.model,
                    usage_details={"input": resp.input_tokens, "output": resp.output_tokens,
                                   "cache_read_input_tokens": resp.cache_read_tokens,
                                   "cache_creation_input_tokens": resp.cache_write_tokens},
                    cost_details={"total": float(resp.cost_usd)},
                    metadata={"provider": resp.provider, "schema": label,
                              "structured_mode": resp.structured_mode})
            return resp


def wrap(provider: Any) -> Any:
    """``provider`` traced when tracing is on, unchanged when it is off."""
    if provider is None or isinstance(provider, TracedProvider) or not enabled():
        return provider
    return TracedProvider(provider)
