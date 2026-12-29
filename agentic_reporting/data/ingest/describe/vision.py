"""The vision client: one picture and one prompt in, text out. Bedrock, or an offline stand-in."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

from agentic_reporting.core.providers import pricing
from agentic_reporting.core.providers.base import ProviderUnavailable
from agentic_reporting.data.ingest.describe.prompt_texts import READ_PROMPT
from agentic_reporting.data.ingest.model import sha256
from agentic_reporting.data.ingest.pdfpages import for_model


@dataclass
class VisionReply:
    """One reply of the model, with its tokens, cost and time."""
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class Vision(Protocol):
    """Anything that answers a prompt about one picture."""
    model: str

    def ask(self, image_png: bytes, prompt: str, *, system: str, max_tokens: int) -> VisionReply: ...


class Throttled(RuntimeError):
    """The model service said "slow down". The step fails with this name so the state machine
    retries it with a pause, instead of counting it as a broken document."""


class BedrockVision:
    """One picture and one prompt through the Bedrock Converse API. No tools, temperature 0."""

    def __init__(self, model: str, region: str | None = None, client: Any = None) -> None:
        pricing.require_price(model)             # an unknown price refuses before any call
        self.model, self.region, self._client = model, region, client

    @property
    def client(self) -> Any:
        """The Bedrock client, made on first use."""
        if self._client is None:
            from agentic_reporting.core.aws_clients import bedrock_runtime
            try:
                self._client = bedrock_runtime(self.region or None)
            except ImportError as e:   # pragma: no cover
                raise ProviderUnavailable("boto3 is not installed: pip install -e '.[llm]'") from e
        return self._client

    def ask(self, image_png: bytes, prompt: str, *, system: str, max_tokens: int) -> VisionReply:
        """One call; ``Throttled`` when the service says to slow down."""
        t0 = time.perf_counter()
        data, fmt = for_model(image_png)          # the cache key stays the PNG's own hash
        try:
            resp = self.client.converse(
                modelId=self.model, system=[{"text": system}],
                messages=[{"role": "user", "content": [
                    {"image": {"format": fmt, "source": {"bytes": data}}},
                    {"text": prompt}]}],
                inferenceConfig={"maxTokens": max_tokens, "temperature": 0})
        except Exception as e:                    # botocore is optional at import time
            resp = getattr(e, "response", None)
            code = str(resp.get("Error", {}).get("Code", "")) if isinstance(resp, dict) else ""
            if code in ("ThrottlingException", "TooManyRequestsException",
                        "ServiceUnavailableException", "ModelNotReadyException"):
                raise Throttled(f"{self.model}: {code}") from e
            raise
        usage = resp.get("usage", {})
        n_in, n_out = int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))
        text = "".join(part.get("text", "") for part in resp["output"]["message"]["content"])
        return VisionReply(text, n_in, n_out, pricing.estimate_cost(self.model, n_in, n_out),
                           int((time.perf_counter() - t0) * 1000))


class FakeVision:
    """Offline stand-in, $0: replies from a table keyed by the picture's hash.

    ``captions[sha]`` and ``reads[sha]`` hold the reply text (JSON, or anything a test wants to
    send back, including garbage). A picture not in the table gets a plain "other" caption or an
    empty page. It proves the plumbing, the cache and the confirm rule; it sees nothing."""

    def __init__(self, captions: dict[str, str] | None = None,
                 reads: dict[str, str] | None = None, model: str = "fake-vision-1") -> None:
        self.model = model
        self.captions, self.reads = captions or {}, reads or {}
        self.calls: list[tuple[str, str]] = []            # (what, picture hash)

    def ask(self, image_png: bytes, prompt: str, *, system: str, max_tokens: int) -> VisionReply:
        """The reply from the table, or the plain default."""
        digest = sha256(image_png)
        if prompt == READ_PROMPT:
            self.calls.append(("read", digest))
            return VisionReply(self.reads.get(digest, '{"elements": []}'))
        self.calls.append(("caption", digest))
        return VisionReply(self.captions.get(
            digest, '{"kind": "other", "caption": "A picture.", "visible_text": ""}'))
