"""The reader's model call: the trained prompt in, plain JSON text out, parsed in code.

The tuned reader was trained to reply with the request as one compact JSON object (the
assistant turn of every training example, ``finetuning/reader``). So it is called exactly as it
was trained: the reader's system prompt, the question as the user turn, no tool definitions,
no schema appended. The reply is parsed into a ``ReadRequest``; anything that does not parse
or validate is an invalid output, and is asked once more with the same words.

One slip is common enough to read in code: a ranking in sort words, ``"order":"desc","limit":5``
for ``"order":"top","n":5`` (ADR-0032). It is read only when the question's own words give that
direction, because the reader has also written "desc" for "least".
"""

from __future__ import annotations

import json
import time
from typing import Any

from pydantic import ValidationError

from agentic_reporting.agents.sales_chat.metric_words import ranking_direction
from agentic_reporting.agents.sales_chat.read_request import READER, ReadRequest
from agentic_reporting.agents.sales_chat.reader import Reading
from agentic_reporting.core import tracing
from agentic_reporting.core.providers.base import LLMResponse, extract_json

READ_MAX_TOKENS = 200
SORT_WORDS = {"desc": "top", "asc": "bottom"}


class PlainJSONReader:
    def __init__(self, provider: Any, max_tokens: int = READ_MAX_TOKENS) -> None:
        self.provider, self.max_tokens = provider, max_tokens
        self.model = f"{getattr(provider, 'name', '?')}/{getattr(provider, 'model', '?')}"

    def read(self, question: str) -> Reading:
        """The reading, after one more call if the first reply was not a valid request."""
        first = self._read_once(question)
        if first.request is not None:
            return first
        return _add_usage(self._read_once(question), first)

    def _read_once(self, question: str) -> Reading:
        t0 = time.perf_counter()
        with tracing.using(READER):
            resp = self.provider.complete(system=READER.text, max_tokens=self.max_tokens,
                                          messages=[{"role": "user", "content": question}])
        out = Reading(None, self.model, latency_ms=resp.latency_ms or int(
                          (time.perf_counter() - t0) * 1000),
                      input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                      cost_usd=resp.cost_usd, api_calls=resp.api_calls)
        text = extract_json(resp.text)
        standard = _standard_ranking(text, question)
        try:
            out.request = ReadRequest.model_validate_json(standard or text)
            out.respelled = standard is not None
        except ValidationError as e:
            out.error = f"invalid output: {e.errors()[0]['msg'] if e.errors() else e}"
        return out


def _standard_ranking(text: str, question: str) -> str | None:
    """The reply with a ranking in sort words put in the request's own words, or None when there
    is none or the question's words do not give the same direction."""
    try:
        reply = json.loads(text)
    except json.JSONDecodeError:
        return None
    rank = reply.get("rank") if isinstance(reply, dict) else None
    if not isinstance(rank, dict) or set(rank) != {"order", "limit"}:
        return None
    order = SORT_WORDS.get(str(rank["order"]))
    if order is None or order != ranking_direction(question):
        return None
    return json.dumps({**reply, "rank": {"order": order, "n": rank["limit"]}})


def _add_usage(reading: Reading, earlier: Reading) -> Reading:
    """``reading`` with the time, tokens, cost and calls of the ``earlier`` one added."""
    reading.latency_ms += earlier.latency_ms
    reading.input_tokens += earlier.input_tokens
    reading.output_tokens += earlier.output_tokens
    reading.cost_usd += earlier.cost_usd
    reading.api_calls += earlier.api_calls
    return reading


class FakeReaderProvider:
    """Offline reader model: a known question gets its request, anything else a refusal.
    ``invalid`` questions get text that is not a request (the invalid-output path)."""

    name, model = "fake", "fake-reader"

    def __init__(self, known: dict[str, ReadRequest] | None = None,
                 invalid: set[str] | None = None) -> None:
        self.known = {k.lower(): v for k, v in (known or {}).items()}
        self.invalid = {k.lower() for k in (invalid or set())}

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema: Any = None, cache_system: bool = True) -> LLMResponse:
        q = str(messages[-1]["content"]).strip().lower()
        if q in self.invalid:
            text = "The question asks about sales."
        elif q in self.known:
            text = self.known[q].to_json()
        else:
            text = ReadRequest(status="refuse", reason="out_of_scope").to_json()
        return LLMResponse(text=text, provider=self.name, model=self.model,
                           input_tokens=len(system + q) // 4, output_tokens=len(text) // 4,
                           cost_usd=0.0, structured_mode="none")
