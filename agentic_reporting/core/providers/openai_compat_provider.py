"""Any OpenAI-compatible chat server (vLLM, SGLang, TGI): the open-weight reader's path.

    OpenAICompatProvider("http://10.41.0.12:8000", "reader")    # vLLM --served-model-name reader

``POST {base_url}/v1/chat/completions`` with temperature 0. With a schema, the request asks
for guided decoding (``response_format: json_schema``; vLLM constrains the tokens to the
schema while decoding) and the reply is still validated here. Cost is 0 per call: a
self-hosted server is paid by the hour, and its cost per 1,000 questions is measured by the
benchmark (``finetuning/reader/bench.py``), not estimated per token. No network call happens
until ``complete``; stdlib only.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from pydantic import BaseModel

from agentic_reporting.core.providers.base import LLMResponse, ProviderUnavailable, validate_text

TIMEOUT_S = 30.0


class OpenAICompatProvider:
    name = "openai-compat"

    def __init__(self, base_url: str, model: str, api_key: str | None = None,
                 timeout_s: float = TIMEOUT_S) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key if api_key is not None else os.environ.get("READER_API_KEY", "")
        self.timeout_s = timeout_s

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(f"{self.base_url}/v1/chat/completions", method="POST",
                                     data=json.dumps(payload).encode("utf-8"), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"{self.base_url} returned HTTP {e.code}: {body}") from e
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise ProviderUnavailable(f"reader server unreachable at {self.base_url}: {e}") from e

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema: type[BaseModel] | None = None,
                 cache_system: bool = True) -> LLMResponse:
        t0 = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self.model, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system},
                         *({"role": m["role"], "content": str(m.get("content", ""))}
                           for m in messages)]}
        if schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "schema": schema.model_json_schema()}}
        body = self._post(payload)
        text = str(((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        usage = body.get("usage") or {}
        return LLMResponse(
            text=text, parsed=validate_text(schema, text) if schema is not None else None,
            provider=self.name, model=self.model,
            input_tokens=int(usage.get("prompt_tokens", 0) or 0),
            output_tokens=int(usage.get("completion_tokens", 0) or 0), cost_usd=0.0,
            structured_mode="json_schema" if schema is not None else "none",
            latency_ms=int((time.perf_counter() - t0) * 1000))
