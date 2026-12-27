"""Amazon Bedrock Guardrails as a second layer behind the code guards (ADR-0034). OFF by default.

    g = guardrail.get()                    # None unless AR_GUARDRAIL_ID is set
    v = g.check_input(question)            # prompt-attack, content and topic filters, PII
    v = g.check_answer(text, sources, q)   # contextual grounding + PII on a document answer

One guardrail (Terraform ``infra/modules/app/guardrail.tf``, ``aref-<env>-guardrail``) is
applied with the standalone ``ApplyGuardrail`` API, never attached to a model call: the code
decides what is checked, and the same guardrail can screen text that never goes to a model.

**Where it runs, and what it does not own.**

* The user's message, after ``prompt_guard.strip_orders``: the managed prompt-attack filter
  catches orders the patterns miss (reworded, other languages). Blocked = refused.
* A document answer, after the code checks passed: contextual grounding (is each claim in the
  cited passages, and does it answer the question) and PII masking. Grounding judges
  DOCUMENT ANSWERS only, and only after the code checker passed every number in them
  (ADR-0002): it can add a refusal, never overrule one, and its score never decides a number.
  Blocked = the code's fallback (a verbatim quote of the best cited passage), as for a failed
  code check.
* Never a SQL answer, never an investigation's lines: those are written or checked by code.

**Fails open, said so.** A guardrail call that errors (throttled, no right, no answer in
``READ_SECONDS``) lets the answer through with ``error`` in its record: the code guards have
already run, and an outage of a second layer must not take the product down. Each skipped check
writes a ``guardrail_skipped`` line and counts ``GuardrailSkipped``, which an alarm watches.
``AR_GUARDRAIL_FAIL=closed`` reverses that. ``check_document`` is the exception: it raises, and the
document screen (``doc_screen.py``, ADR-0048) fails closed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting import jsonlines, metrics, progress

READ_SECONDS = 4.0          # a second layer may not hold up the answer for longer, twice at most


@dataclass
class Verdict:
    blocked: bool
    masked: str | None = None             # the text with personal data masked, when masked
    reasons: list[str] = field(default_factory=list)
    units: dict[str, int] = field(default_factory=dict)   # text units billed, per policy
    low_only: bool = False                # blocked, but only by content filters with LOW confidence
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"blocked": self.blocked, "masked": self.masked is not None,
                "reasons": self.reasons, "units": self.units, "error": self.error}


def _reasons(assessments: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """(blocked, reasons) from ApplyGuardrail's assessments. A masked (ANONYMIZED) entity is a
    reason, not a block."""
    blocked, out = False, []
    for a in assessments or []:
        for policy, body in a.items():
            if not isinstance(body, dict):
                continue
            for group in body.values():
                for item in group if isinstance(group, list) else []:
                    if not isinstance(item, dict):
                        continue
                    action = str(item.get("action", ""))
                    what = item.get("type") or item.get("name") or item.get("match") or "?"
                    if action == "BLOCKED":
                        blocked = True
                    if action in ("BLOCKED", "ANONYMIZED"):
                        out.append(f"{policy}:{what}:{action.lower()}")
    return blocked, out


def _low_only(assessments: list[dict[str, Any]]) -> bool:
    """True when everything that blocked is a content filter that says its own confidence is LOW."""
    blocks = [item for a in assessments or [] for body in a.values() if isinstance(body, dict)
              for group in body.values() for item in (group if isinstance(group, list) else [])
              if isinstance(item, dict) and item.get("action") == "BLOCKED"]
    return bool(blocks) and all(item.get("confidence") == "LOW" for item in blocks)


class BedrockGuardrail:
    """ApplyGuardrail on one guardrail id and version, in the function's own region."""

    def __init__(self, guardrail_id: str, version: str = "DRAFT", client: Any = None,
                 fail_closed: bool = False) -> None:
        self.id, self.version, self.fail_closed = guardrail_id, version, fail_closed
        if client is None:
            from agentic_reporting.aws_clients import bedrock_runtime
            client = bedrock_runtime(read_seconds=READ_SECONDS, attempts=2)
        self.client = client

    def _call(self, source: str, content: list[dict[str, Any]]) -> Verdict:
        """One ApplyGuardrail call and its verdict. An error is raised to the caller."""
        with progress.stage("guardrail"):
            r = self.client.apply_guardrail(guardrailIdentifier=self.id,
                                            guardrailVersion=self.version,
                                            source=source, content=content)
        blocked, reasons = _reasons(r.get("assessments", []))
        units = {k: int(v) for k, v in (r.get("usage") or {}).items() if isinstance(v, int) and v}
        masked = None
        if r.get("action") == "GUARDRAIL_INTERVENED" and not blocked:
            outs = [o.get("text", "") for o in r.get("outputs", []) if o.get("text")]
            masked = " ".join(outs) or None
        return Verdict(blocked=blocked, masked=masked, reasons=reasons, units=units,
                       low_only=_low_only(r.get("assessments", [])))

    def _apply(self, source: str, content: list[dict[str, Any]]) -> Verdict:
        try:
            return self._call(source, content)
        except Exception as e:  # noqa: BLE001  the outage of a second layer is recorded, not raised
            jsonlines.emit({"event": "guardrail_skipped", "source": source, "error": type(e).__name__})
            metrics.count("GuardrailSkipped")
            return Verdict(blocked=self.fail_closed, error=type(e).__name__)

    def check_document(self, text: str) -> Verdict:
        """The input filters on a text that is about to be stored (ADR-0048). An error is RAISED:
        nobody waits for an upload, so the caller holds the file instead of letting it through."""
        return self._call("INPUT", [{"text": {"text": text, "qualifiers": ["guard_content"]}}])

    def check_input(self, text: str) -> Verdict:
        return self._apply("INPUT", [{"text": {"text": text, "qualifiers": ["guard_content"]}}])

    def check_answer(self, text: str, sources: list[str], question: str) -> Verdict:
        content = [{"text": {"text": "\n\n".join(sources)[:100_000],
                             "qualifiers": ["grounding_source"]}},
                   {"text": {"text": question, "qualifiers": ["query"]}},
                   {"text": {"text": text, "qualifiers": ["guard_content"]}}]
        return self._apply("OUTPUT", content)


_OVERRIDE: list[Any] = []


def get() -> Any:
    """The configured guardrail, or None (off). Tests set one with ``use``."""
    if _OVERRIDE:
        return _OVERRIDE[-1]
    gid = os.environ.get("AR_GUARDRAIL_ID", "").strip()
    if not gid:
        return None
    return BedrockGuardrail(gid, os.environ.get("AR_GUARDRAIL_VERSION", "DRAFT").strip() or "DRAFT",
                            fail_closed=os.environ.get("AR_GUARDRAIL_FAIL", "open") == "closed")


class use:  # noqa: N801  a context manager, read as "with guardrail.use(fake):"
    """Use ``g`` as the guardrail inside a ``with`` block (tests and the red-team eval)."""

    def __init__(self, g: Any) -> None:
        self.g = g

    def __enter__(self) -> Any:
        _OVERRIDE.append(self.g)
        return self.g

    def __exit__(self, *exc: Any) -> None:
        _OVERRIDE.remove(self.g)
