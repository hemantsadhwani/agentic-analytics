"""Where finished spans go (ADR-0037). Loaded only when tracing is on (``tracing.get_tracer``).

Two routes, picked by ``AR_TRACE_EXPORT``:

* ``log``: one JSON line per span on stdout, written the moment the span ends. In Lambda that
  is the function's own log group, so it needs no permission beyond writing logs. The line
  carries ``trace_id`` under the same name the product's other log lines use, so one log
  query on a trace id returns the spans and the events of both agents.
* ``otlp``: the spans are held in memory and sent by ``flush()`` to CloudWatch's OTLP address
  (``https://xray.<region>.amazonaws.com/v1/traces``) as OTLP/HTTP JSON, signed with the
  function's own role (SigV4, service ``xray``). No collector, no agent, no layer.

Neither route starts a thread. A Lambda is frozen right after it answers and the demand
worker forks child processes; a background sender is wrong for both.

Settings of the ``otlp`` route: ``AR_TRACE_ENDPOINT`` (default: the region's address),
``AR_TRACE_LOG_GROUP`` and ``AR_TRACE_LOG_STREAM`` (optional: store the spans in that log group
of ours; without them CloudWatch needs Transaction Search switched on for the account).
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import StatusCode

from agentic_reporting.core import jsonlines

MAX_HELD = 2000                   # spans kept between two flushes; the oldest are dropped first
BATCH = 500                       # spans per request
TIMEOUT = 3.0                     # seconds for one request
STATUS = {StatusCode.UNSET: "UNSET", StatusCode.OK: "OK", StatusCode.ERROR: "ERROR"}
STATUS_CODE = {StatusCode.UNSET: 0, StatusCode.OK: 1, StatusCode.ERROR: 2}
# OTLP's SpanKind numbers: INTERNAL 1, SERVER 2, CLIENT 3, PRODUCER 4, CONSUMER 5.
KIND_CODE = {"INTERNAL": 1, "SERVER": 2, "CLIENT": 3, "PRODUCER": 4, "CONSUMER": 5}


def _hex(n: int, width: int) -> str:
    return format(n, f"0{width}x")


def line(span: ReadableSpan) -> dict[str, Any]:
    """One span as one log line."""
    ctx = span.get_span_context()
    start, end = span.start_time or 0, span.end_time or 0
    out: dict[str, Any] = {
        "at": datetime.fromtimestamp(end / 1e9, UTC).isoformat(timespec="milliseconds"),
        "event": "span", "trace_id": _hex(ctx.trace_id, 32), "span_id": _hex(ctx.span_id, 16),
        "parent_span_id": _hex(span.parent.span_id, 16) if span.parent is not None else None,
        "name": span.name, "kind": span.kind.name, "ms": round((end - start) / 1e6, 1),
        "start_ns": start, "status": STATUS[span.status.status_code],
        "service": span.resource.attributes.get("service.name"),
        "attributes": dict(span.attributes or {}),
    }
    if span.status.description:
        out["status_message"] = span.status.description
    return out


class LineExporter(SpanExporter):
    """Each span as one JSON line on ``stream`` (stdout by default, read when the span ends)."""

    def __init__(self, stream: Any = None) -> None:
        self.stream = stream

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        out = self.stream or sys.stdout     # looked up per call: tests swap stdout
        for s in spans:
            jsonlines.emit(line(s), out)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


# --- OTLP/HTTP in JSON --------------------------------------------------------------------------------

def any_value(v: Any) -> dict[str, Any]:
    """An attribute value as OTLP's ``AnyValue`` (a 64-bit integer travels as text in JSON)."""
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [any_value(x) for x in v]}}
    return {"stringValue": str(v)}


def key_values(attrs: Any) -> list[dict[str, Any]]:
    return [{"key": k, "value": any_value(v)} for k, v in (attrs or {}).items()]


def otlp_json(spans: Sequence[ReadableSpan]) -> dict[str, Any]:
    """The spans as one OTLP ``ExportTraceServiceRequest`` in its JSON form: ids as hex text,
    times as text nanoseconds, enums as numbers."""
    by_resource: dict[int, tuple[Any, dict[str, list[dict[str, Any]]]]] = {}
    for s in spans:
        ctx = s.get_span_context()
        item: dict[str, Any] = {
            "traceId": _hex(ctx.trace_id, 32), "spanId": _hex(ctx.span_id, 16),
            "name": s.name, "kind": KIND_CODE.get(s.kind.name, 1),
            "startTimeUnixNano": str(s.start_time or 0), "endTimeUnixNano": str(s.end_time or 0),
            "attributes": key_values(s.attributes),
            "status": {"code": STATUS_CODE[s.status.status_code]},
        }
        if s.parent is not None:
            item["parentSpanId"] = _hex(s.parent.span_id, 16)
        if s.status.description:
            item["status"]["message"] = s.status.description
        scope = s.instrumentation_scope.name if s.instrumentation_scope else ""
        _, scopes = by_resource.setdefault(id(s.resource), (s.resource, {}))
        scopes.setdefault(scope, []).append(item)
    return {"resourceSpans": [
        {"resource": {"attributes": key_values(res.attributes)},
         "scopeSpans": [{"scope": {"name": name}, "spans": items}
                        for name, items in scopes.items()]}
        for res, scopes in by_resource.values()]}


@dataclass(frozen=True)
class LogTarget:
    """The CloudWatch log group (and stream) the spans are filed under; no group = the default."""

    group: str | None = None
    stream: str | None = None


class CloudWatchOtlp(SpanExporter):
    """Sends spans to CloudWatch's OTLP address, signed with this process's AWS credentials."""

    def __init__(self, endpoint: str, region: str, *, logs: LogTarget | None = None,
                 credentials: Any = None, send: Any = None) -> None:
        self.endpoint, self.region, self.timeout = endpoint, region, TIMEOUT
        self.headers = {"Content-Type": "application/json"}
        if logs is not None and logs.group:
            self.headers["x-aws-log-group"] = logs.group
            self.headers["x-aws-log-stream"] = logs.stream or "default"
        self._credentials, self._send = credentials, send or self._post

    @classmethod
    def from_env(cls) -> CloudWatchOtlp:
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        if not region:
            raise RuntimeError("AR_TRACE_EXPORT=otlp needs AWS_REGION")
        logs = LogTarget(os.environ.get("AR_TRACE_LOG_GROUP") or None,
                         os.environ.get("AR_TRACE_LOG_STREAM")
                         or os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or None)
        return cls(os.environ.get("AR_TRACE_ENDPOINT")
                   or f"https://xray.{region}.amazonaws.com/v1/traces", region, logs=logs)

    def signed(self, body: bytes) -> dict[str, str]:
        """The request's headers with a SigV4 signature for the service ``xray``."""
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        if self._credentials is None:
            import botocore.session
            self._credentials = botocore.session.get_session().get_credentials()
        if self._credentials is None:
            raise RuntimeError("no AWS credentials to sign the trace request")
        req = AWSRequest(method="POST", url=self.endpoint, data=body, headers=dict(self.headers))
        SigV4Auth(self._credentials.get_frozen_credentials(), "xray", self.region).add_auth(req)
        return dict(req.headers)

    def _post(self, body: bytes, headers: dict[str, str], timeout: float) -> int:
        req = urllib.request.Request(self.endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:   # noqa: S310 - https, our endpoint
                return int(resp.status)
        except urllib.error.HTTPError as e:
            return int(e.code)

    def export(self, spans: Sequence[ReadableSpan], timeout: float | None = None
               ) -> SpanExportResult:
        if not spans:
            return SpanExportResult.SUCCESS
        body = json.dumps(otlp_json(spans), default=str).encode("utf-8")
        status = self._send(body, self.signed(body), timeout or self.timeout)
        if status != 200:
            raise RuntimeError(f"the trace address answered HTTP {status}")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class Held(SpanProcessor):
    """Keeps ended spans in memory until ``force_flush``, then sends them on the calling thread.

    No thread of its own: the request that made the spans pays for sending them, within the
    time limit it gives. A send that fails drops those spans (reported once by ``tracing``)."""

    def __init__(self, exporter: Any, max_held: int = MAX_HELD) -> None:
        self.exporter, self.max_held = exporter, max_held
        self._held: list[ReadableSpan] = []
        self._lock = threading.Lock()
        self.dropped = 0

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        if not span.get_span_context().trace_flags.sampled:
            return
        with self._lock:
            self._held.append(span)
            if len(self._held) > self.max_held:
                del self._held[0]
                self.dropped += 1

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        import time
        deadline = time.monotonic() + timeout_millis / 1000
        with self._lock:
            spans, self._held = self._held, []
        for i in range(0, len(spans), BATCH):
            left = deadline - time.monotonic()
            if left <= 0:
                self.dropped += len(spans) - i
                raise TimeoutError(f"{len(spans) - i} spans not sent within the time limit")
            self.exporter.export(spans[i:i + BATCH], timeout=min(left, TIMEOUT))
        return True

    def shutdown(self) -> None:
        with contextlib.suppress(Exception):   # shutting down: nothing left to tell
            self.force_flush(int(TIMEOUT * 1000))


class Collector(SpanProcessor):
    """Keeps the finished spans of the last few traces of THIS process, as ``line`` dicts, so the
    answer can carry its own trace (``trace_view.py``) without a query to AWS. Bounded: at most
    ``MAX_TRACES`` traces (the oldest goes first) and ``MAX_SPANS`` spans each. Thread-safe:
    an investigation's agents end spans on several threads at once."""

    MAX_TRACES = 32
    MAX_SPANS = 600

    def __init__(self) -> None:
        from collections import OrderedDict
        self._traces: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._lock = threading.Lock()

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        rec = line(span)
        with self._lock:
            spans = self._traces.get(rec["trace_id"])
            if spans is None:
                spans = self._traces[rec["trace_id"]] = []
                while len(self._traces) > self.MAX_TRACES:
                    self._traces.popitem(last=False)
            if len(spans) < self.MAX_SPANS:
                spans.append(rec)

    def take(self, trace_id: str) -> list[dict[str, Any]]:
        """The spans of one trace, removed from memory (empty when unknown)."""
        with self._lock:
            return self._traces.pop(trace_id, [])

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def processor_for(mode: str) -> SpanProcessor:
    """The span processor of one export route (``tracing.MODES``)."""
    if mode == "log":
        return SimpleSpanProcessor(LineExporter())
    if mode == "otlp":
        return Held(CloudWatchOtlp.from_env())
    raise ValueError(f"unknown trace export route: {mode}")
