"""Tracing with OpenTelemetry and its GenAI names (ADR-0037; replaces Langfuse, ADR-0009).

What one trace shows when tracing is on:

* **A question.** One root span for the sales assistant. Under it: each agent of an
  investigation, each tool, each check, and every model call with its model, tokens and cost.
* **A demand review.** One trace across three functions: the sales assistant's call, the
  demand agent's front door, and its worker. The caller sends the standard ``traceparent``
  header; the front door hands it to the worker.
* **A report run.** One trace per process step; the thread id is the ``session.id``.

The span names and attributes follow OpenTelemetry's GenAI conventions (``invoke_agent
<agent>``, ``execute_tool <tool>``, ``chat <model>``, ``gen_ai.usage.input_tokens`` ...). The
conventions carry no cost field, so cost is our own attribute, ``aref.cost_usd``: the number
the provider already computed, the same one the audit row and the run record hold.

Rules:

* **Off by default.** On only when ``AR_TRACE_EXPORT`` names where the spans go: ``log`` (one
  JSON line per span on stdout, so in Lambda the function's own log group) or ``otlp``
  (CloudWatch's OTLP address, signed with the function's own role). ``AR_TRACING=off`` wins.
* **Fail open.** A tracing error is logged once and dropped. It never stops an answer, and it
  never hides an error from the code being traced.
* **No thread, no collector.** Spans are written when they end (``log``) or held and sent by
  ``flush()`` at the end of the request (``otlp``), within a time limit. A frozen or forked
  process therefore leaves nothing half sent.
* **No text by default.** Prompts, answers and SQL stay out of spans unless
  ``AR_TRACE_CONTENT=1``. Names, timings, tokens, cost and check results are always there.
* **Our own provider.** The tracer provider is private to this module and never installed as
  OpenTelemetry's global one, so no library starts emitting spans we did not design.
* **Not the audit.** The hash-chained audit row stays the record of what was published, and
  the run record stays the record of an investigation. A trace is for finding where time and
  money went, and it can be sampled or deleted.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

log = logging.getLogger(__name__)

_OFF = {"0", "off", "false", "no"}
_ON = {"1", "on", "true", "yes"}
MODES = ("log", "otlp")
TEXT_LIMIT = 4000                 # characters of a prompt, an answer or a metadata value
FLUSH_SECONDS = 3.0               # how long flush() may hold a request

# OpenTelemetry GenAI conventions, by their literal names (tests compare them with the installed
# conventions package, which still calls them "development").
OPERATION = "gen_ai.operation.name"
AGENT_NAME = "gen_ai.agent.name"
TOOL_NAME = "gen_ai.tool.name"
PROVIDER_NAME = "gen_ai.provider.name"
REQUEST_MODEL = "gen_ai.request.model"
RESPONSE_MODEL = "gen_ai.response.model"
MAX_TOKENS = "gen_ai.request.max_tokens"
INPUT_TOKENS = "gen_ai.usage.input_tokens"
OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
CACHE_READ_TOKENS = "gen_ai.usage.cache_read.input_tokens"
CACHE_WRITE_TOKENS = "gen_ai.usage.cache_creation.input_tokens"
SESSION_ID = "session.id"
# Ours (the conventions have no name for them).
COST = "aref.cost_usd"
KIND = "aref.kind"
INPUT = "aref.input"
OUTPUT = "aref.output"

_USAGE = {"input": INPUT_TOKENS, "output": OUTPUT_TOKENS,
          "cache_read_input_tokens": CACHE_READ_TOKENS,
          "cache_creation_input_tokens": CACHE_WRITE_TOKENS}

_lock = threading.Lock()
_provider: Any = None             # an opentelemetry.sdk TracerProvider, or None (off)
_processor: Any = None            # its one span processor (flush() calls it directly)
_tracer: Any = None
_collector: Any = None            # trace_export.Collector: recent traces' spans, for the page
_resolved = False
_warned = False
_ROOT: ContextVar[Any] = ContextVar("agentic_reporting_trace_root", default=None)
_LAST: ContextVar[str | None] = ContextVar("agentic_reporting_trace_last", default=None)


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


def capture_content() -> bool:
    """True only when ``AR_TRACE_CONTENT=1``: prompts, answers and SQL go into spans."""
    return os.environ.get("AR_TRACE_CONTENT", "0").strip().lower() in _ON


def export_mode() -> str | None:
    """``log`` or ``otlp`` when the environment turns tracing on, else None."""
    if os.environ.get("AR_TRACING", "").strip().lower() in _OFF:
        return None
    mode = os.environ.get("AR_TRACE_EXPORT", "").strip().lower()
    return mode if mode in MODES else None


def service_name() -> str:
    return (os.environ.get("AR_TRACE_SERVICE") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
            or "agentic-analytics")


def _install(processor: Any) -> None:
    """Build our own tracer provider around ``processor`` (never the global one)."""
    global _provider, _processor, _tracer, _collector
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    attrs = {"service.name": service_name()}
    if env := os.environ.get("AR_ENV"):
        attrs["deployment.environment.name"] = env
    if release := os.environ.get("AR_RELEASE"):
        attrs["service.version"] = release
    _provider = TracerProvider(resource=Resource.create(attrs))
    _provider.add_span_processor(processor)
    from agentic_reporting.core.trace_export import Collector
    _collector = Collector()            # the answer's own trace, for the page (trace_view.py)
    _provider.add_span_processor(_collector)
    _processor = processor
    _tracer = _provider.get_tracer("agentic_reporting")


def get_tracer() -> Any:
    """Our tracer, or ``None`` when tracing is off. Resolved once per process."""
    global _resolved, _provider, _processor, _tracer
    if _resolved:
        return _tracer
    with _lock:
        if _resolved:
            return _tracer
        mode = export_mode()
        if mode is not None:
            try:
                from agentic_reporting.core import trace_export
                _install(trace_export.processor_for(mode))
            except Exception as e:   # noqa: BLE001 - SDK missing or misconfigured: run untraced
                _warn(e)
                _provider = _processor = _tracer = None
        _resolved = True
    return _tracer


def set_exporter(exporter: Any) -> None:
    """Send every span to ``exporter`` as it ends (tests pass an in-memory one). ``None`` = off."""
    global _resolved, _provider, _processor, _tracer, _warned
    with _lock:
        _provider = _processor = _tracer = None
        _warned = False
        if exporter is not None:
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor
            _install(SimpleSpanProcessor(exporter))
        _resolved = True


def set_tracer(tracer: Any) -> None:
    """Use this tracer as it is (tests pass a broken one to prove tracing fails open)."""
    global _resolved, _provider, _processor, _tracer, _warned
    with _lock:
        _provider = _processor = None
        _tracer, _warned, _resolved = tracer, False, True


def reset() -> None:
    """Forget the resolved tracer, so the next call reads the environment again."""
    global _resolved, _provider, _processor, _tracer, _warned, _collector
    with _lock:
        _provider = _processor = _tracer = _collector = None
        _resolved = _warned = False


def enabled() -> bool:
    return get_tracer() is not None


def take(trace_id: str | None) -> list[dict[str, Any]]:
    """The finished spans of one trace of this process, as span lines, removed from memory.
    Empty when tracing is off or the trace is unknown. Never raises."""
    if not trace_id or _collector is None:
        return []
    try:
        return _collector.take(trace_id)
    except Exception as e:   # noqa: BLE001 - tracing must never break the traced code
        _warn(e)
        return []


def flush(seconds: float = FLUSH_SECONDS) -> None:
    """Send held spans now, within ``seconds`` (a Lambda freezes after it answers)."""
    get_tracer()
    if _processor is None:
        return
    try:
        # The processor, not the provider: the SDK's provider logs a stack trace on every
        # failed flush, and one line, once, is all a failed send deserves.
        _processor.force_flush(int(seconds * 1000))
    except Exception as e:   # noqa: BLE001 - tracing must never break the traced code
        _warn(e)


# --- attributes ---------------------------------------------------------------------------------

def _value(v: Any) -> Any:
    """A span attribute value: a plain scalar as it is, anything else as short JSON text."""
    if isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v[:TEXT_LIMIT]
    if isinstance(v, (list, tuple)) and v and all(isinstance(x, str) for x in v):
        return [x[:TEXT_LIMIT] for x in v]
    try:
        return json.dumps(v, default=str, ensure_ascii=False)[:TEXT_LIMIT]
    except Exception:   # noqa: BLE001
        return str(v)[:TEXT_LIMIT]


def provider_name(name: str | None) -> str | None:
    """Our provider name as the conventions spell it (``bedrock-converse`` -> ``aws.bedrock``)."""
    if not name:
        return None
    return "aws.bedrock" if name.startswith("bedrock") else name


def _content(kw: dict[str, Any]) -> dict[str, Any]:
    """The input and output text, only when the content switch is on."""
    out: dict[str, Any] = {}
    if capture_content():
        if kw.get("input") is not None:
            out[INPUT] = _value(kw["input"])
        if kw.get("output") is not None:
            out[OUTPUT] = _value(kw["output"])
    return out


def _model_numbers(kw: dict[str, Any]) -> dict[str, Any]:
    """A model call's numbers: token counts, cost, and the max tokens it asked for."""
    out = {_USAGE[k]: int(v) for k, v in (kw.get("usage_details") or {}).items()
           if k in _USAGE and v is not None}
    cost = (kw.get("cost_details") or {}).get("total")
    if cost is not None:
        out[COST] = float(cost)
    max_tokens = (kw.get("model_parameters") or {}).get("max_tokens")
    if max_tokens is not None:
        out[MAX_TOKENS] = int(max_tokens)
    return out


def _attributes(kw: dict[str, Any]) -> dict[str, Any]:
    """The keyword arguments of ``observation`` / ``update`` as span attributes."""
    out = _content(kw)
    out.update({f"aref.{k}": _value(v) for k, v in (kw.get("metadata") or {}).items() if v is not None})
    out.update(_model_numbers(kw))
    if kw.get("provider"):
        out[PROVIDER_NAME] = provider_name(kw["provider"])
    out.update({k: _value(v) for k, v in (kw.get("attributes") or {}).items() if v is not None})
    return out


def _named(name: str, as_type: str, kw: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The span's name and first attributes, by the GenAI conventions where they have a name."""
    if as_type == "generation":
        model = kw.get("model") or "model"
        return f"chat {model}", {OPERATION: "chat", REQUEST_MODEL: model}
    if as_type == "agent":
        return f"invoke_agent {name}", {OPERATION: "invoke_agent", AGENT_NAME: name}
    if as_type == "tool":
        return f"execute_tool {name}", {OPERATION: "execute_tool", TOOL_NAME: name}
    return name, {KIND: as_type}


def _kind(kw: dict[str, Any], as_type: str) -> Any:
    from opentelemetry.trace import SpanKind
    asked = str(kw.get("kind") or ("client" if as_type == "generation" else "internal")).upper()
    return getattr(SpanKind, asked, SpanKind.INTERNAL)


def _fail(span: Any, message: str) -> None:
    from opentelemetry.trace import Status, StatusCode
    span.set_status(Status(StatusCode.ERROR, message[:500]))


class _Safe:
    """An observation whose calls cannot raise and that respects the content switch."""

    def __init__(self, span: Any) -> None:
        self._span = span

    def update(self, **kw: Any) -> None:
        try:
            if kw.get("model"):
                self._span.set_attribute(RESPONSE_MODEL, str(kw["model"]))
            for k, v in _attributes(kw).items():
                self._span.set_attribute(k, v)
            if str(kw.get("level") or "").upper() == "ERROR":
                _fail(self._span, str(kw.get("status_message") or "error"))
        except Exception as e:   # noqa: BLE001
            _warn(e)

    def score(self, *, name: str, value: Any, **_: Any) -> None:
        try:
            self._span.set_attribute(f"aref.score.{name}", _value(value))
        except Exception as e:   # noqa: BLE001
            _warn(e)

    def score_trace(self, *, name: str, value: Any, **_: Any) -> None:
        """A score on the trace: an attribute of its root span (the nearest ``trace()``)."""
        try:
            (_ROOT.get() or self._span).set_attribute(f"aref.score.{name}", _value(value))
        except Exception as e:   # noqa: BLE001
            _warn(e)


@contextlib.contextmanager
def observation(name: str, *, as_type: str = "span", **kw: Any) -> Iterator[Any]:
    """A child span of whatever is current (or a root one). Yields a no-op when off.

    ``as_type``: ``agent``, ``tool`` and ``generation`` get the GenAI names; anything else
    (``span``, ``chain``, ``guardrail``) keeps ``name`` and says its kind in ``aref.kind``.
    ``kw``: ``input`` / ``output`` (kept only with the content switch on), ``metadata`` (a dict;
    each key becomes ``aref.<key>``), ``model``, ``model_parameters``, ``provider``, ``kind``
    (``client`` / ``server`` for a call that crosses to another agent) and ``attributes`` (set
    as they are). An exception from the body is recorded on the span and re-raised unchanged.
    """
    tracer = get_tracer()
    if tracer is None:
        yield NULL
        return
    try:
        span_name, attrs = _named(name, as_type, kw)
        attrs.update(_attributes(kw))
        cm = tracer.start_as_current_span(span_name, kind=_kind(kw, as_type), attributes=attrs,
                                          record_exception=False, set_status_on_exception=False)
        span = cm.__enter__()
    except Exception as e:   # noqa: BLE001
        _warn(e)
        yield NULL
        return
    try:
        yield _Safe(span)
    except BaseException as exc:
        with contextlib.suppress(Exception):
            span.set_attribute("error.type", type(exc).__name__)
            _fail(span, f"{type(exc).__name__}: {exc}")
        with contextlib.suppress(Exception):
            cm.__exit__(None, None, None)
        raise
    else:
        with contextlib.suppress(Exception):
            cm.__exit__(None, None, None)


@contextlib.contextmanager
def trace(name: str, *, session_id: str | None = None, user_id: str | None = None,
          tags: list[str] | None = None, as_type: str = "agent", **kw: Any) -> Iterator[Any]:
    """The root of one piece of work (a question, a review, a report step). Trace scores set
    inside it land on this span. Under a span that is already current it is a child."""
    attrs = dict(kw.pop("attributes", None) or {})
    if session_id:
        attrs[SESSION_ID] = session_id
    if user_id:
        attrs["user.id"] = user_id
    if tags:
        attrs["aref.tags"] = list(tags)
    with observation(name, as_type=as_type, attributes=attrs, **kw) as root:
        token = _ROOT.set(root._span) if root is not NULL else None
        if token is not None:
            _LAST.set(trace_id())
        try:
            yield root
        finally:
            if token is not None:
                _ROOT.reset(token)


def last_trace_id(clear: bool = False) -> str | None:
    """The id of the trace most recently started in this context, after it has ended (a log
    line written once the answer is back names its trace this way). ``clear`` forgets it."""
    if clear:
        _LAST.set(None)
        return None
    return _LAST.get()


def annotate(**metadata: Any) -> None:
    """Add ``aref.<key>`` attributes to the span that is current now (an id, a verdict, a
    count). Nothing when tracing is off or no span is open; never text a person wrote."""
    if get_tracer() is None:
        return
    try:
        from opentelemetry import trace as ot
        span = ot.get_current_span()
        for k, v in metadata.items():
            if v is not None:
                span.set_attribute(f"aref.{k}", _value(v))
    except Exception as e:   # noqa: BLE001
        _warn(e)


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


# --- one trace across two agents (W3C trace context) ------------------------------------------------

def trace_id() -> str | None:
    """The current trace's id (32 hex characters), or None when no span is open."""
    if get_tracer() is None:
        return None
    try:
        from opentelemetry import trace as ot
        ctx = ot.get_current_span().get_span_context()
        return f"{ctx.trace_id:032x}" if ctx.is_valid else None
    except Exception as e:   # noqa: BLE001
        _warn(e)
        return None


def traceparent() -> str | None:
    """The W3C ``traceparent`` header value for the current span, or None when there is none."""
    if get_tracer() is None:
        return None
    try:
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
        carrier: dict[str, str] = {}
        TraceContextTextMapPropagator().inject(carrier)
        return carrier.get("traceparent")
    except Exception as e:   # noqa: BLE001
        _warn(e)
        return None


@contextlib.contextmanager
def remote(header: str | None) -> Iterator[None]:
    """Make the caller's span (its ``traceparent`` header) the parent of spans opened inside.
    A missing or malformed header, or tracing off: nothing happens."""
    token = None
    if header and get_tracer() is not None:
        try:
            from opentelemetry import context as ot_context
            from opentelemetry.trace.propagation.tracecontext import (
                TraceContextTextMapPropagator,
            )
            ctx = TraceContextTextMapPropagator().extract({"traceparent": str(header)[:120]})
            token = ot_context.attach(ctx)
        except Exception as e:   # noqa: BLE001
            _warn(e)
    try:
        yield
    finally:
        if token is not None:
            with contextlib.suppress(Exception):
                from opentelemetry import context as ot_context
                ot_context.detach(token)


# --- model calls --------------------------------------------------------------------------------------

class TracedProvider:
    """A provider whose every ``complete`` call is a ``chat <model>`` span.

    Records the model, tokens (input, output, cache read, cache write) and the cost the
    provider already computed, so a trace's cost is the same number the audit row has.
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
        if item == "pick_tool":                  # a model call too: traced like complete()
            native = self.inner.pick_tool        # AttributeError when it has none
            return lambda **kw: self._pick_tool(native, **kw)
        return getattr(self.inner, item)

    def _pick_tool(self, native: Any, **kw: Any) -> Any:
        """The provider's own tool calling (``providers.base.pick_tool``, native path): one
        model call, so one span with its model, tokens and cost, like ``complete``."""
        with observation(
                "llm.ToolPick", as_type="generation", model=self.model, provider=self.name,
                input={"system": kw.get("system"), "messages": kw.get("messages")},
                model_parameters={"max_tokens": kw.get("max_tokens")},
                metadata={"schema": "ToolPick"}) as gen:
            got = native(**kw)
            if gen is not NULL:
                gen.update(output={"tool": got.tool, "arguments": got.arguments},
                           model=got.model, provider=got.provider,
                           usage_details={"input": got.input_tokens, "output": got.output_tokens},
                           cost_details={"total": float(got.cost_usd)},
                           metadata={"structured_mode": got.path})
            return got

    def complete(self, **kw: Any) -> Any:
        schema = kw.get("schema")
        label = getattr(schema, "__name__", None) or "text"
        with observation(
                f"llm.{label}", as_type="generation", model=self.model, provider=self.name,
                input={"system": kw.get("system"), "messages": kw.get("messages")},
                model_parameters={"max_tokens": kw.get("max_tokens")},
                metadata={"schema": label}) as gen:
            resp = self.inner.complete(**kw)
            if gen is not NULL:
                parsed = getattr(resp, "parsed", None)
                out = parsed.model_dump() if hasattr(parsed, "model_dump") else resp.text
                gen.update(
                    output=out, model=resp.model, provider=resp.provider,
                    usage_details={"input": resp.input_tokens, "output": resp.output_tokens,
                                   "cache_read_input_tokens": resp.cache_read_tokens,
                                   "cache_creation_input_tokens": resp.cache_write_tokens},
                    cost_details={"total": float(resp.cost_usd)},
                    metadata={"structured_mode": resp.structured_mode})
            return resp


def wrap(provider: Any) -> Any:
    """``provider`` traced when tracing is on, unchanged when it is off."""
    if provider is None or isinstance(provider, TracedProvider) or not enabled():
        return provider
    return TracedProvider(provider)
