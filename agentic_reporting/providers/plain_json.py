"""The reader's model call: the trained prompt in, plain JSON text out, parsed in code.

The tuned reader was trained to reply with the request as one compact JSON object (the
assistant turn of every training example, ``finetuning/reader``). So it is called exactly as it
was trained: the reader's system prompt, the question as the user turn, no tool definitions,
no schema appended. The reply is parsed into a ``ReadRequest``; anything that does not parse
or validate is an invalid output (counted, never repaired: a repair call would double the
latency of the one path that has to be fast, and the product already has an answer for it).
"""

from __future__ import annotations

import time
from typing import Any

from pydantic import ValidationError

from agentic_reporting.providers.base import LLMResponse, extract_json
from agentic_reporting.read_request import SYSTEM_PROMPT, ReadRequest
from agentic_reporting.reader import Reading

READ_MAX_TOKENS = 200


class PlainJSONReader:
    def __init__(self, provider: Any, system: str = SYSTEM_PROMPT,
                 max_tokens: int = READ_MAX_TOKENS) -> None:
        self.provider, self.system, self.max_tokens = provider, system, max_tokens
        self.model = f"{getattr(provider, 'name', '?')}/{getattr(provider, 'model', '?')}"

    def read(self, question: str) -> Reading:
        t0 = time.perf_counter()
        resp = self.provider.complete(system=self.system, max_tokens=self.max_tokens,
                                      messages=[{"role": "user", "content": question}])
        out = Reading(None, self.model, latency_ms=resp.latency_ms or int(
                          (time.perf_counter() - t0) * 1000),
                      input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                      cost_usd=resp.cost_usd, api_calls=resp.api_calls)
        try:
            out.request = ReadRequest.model_validate_json(extract_json(resp.text))
        except ValidationError as e:
            out.error = f"invalid output: {e.errors()[0]['msg'] if e.errors() else e}"
        return out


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
