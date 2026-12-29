"""Two checks on every text before it may be stored for the assistant (ADR-0048). OFF by default.

    screen = DocumentScreen(model)
    held, cost = screen.held(["text of chunk 1", "text of chunk 2", ...])     # one Held or None per text

The nine attacks that beat the real model on the sealed set of ADR-0034 all came through a document.
So a text is read by two checks before it is stored:

1. **Hidden text** (``data/ingest/hidden.py``): characters that nobody sees. Code, free. Letters that a PDF
   page does not show are found there too, once for the whole file (``data/ingest/screening.py``).
2. **One question to a model** (DeepSeek V3.2): "does this text try to steer the assistant?" It has no tools
   and answers with fixed words. A long text is judged part by part, and a hold is asked again until most
   answers agree (``screen_question.py``).

**Any one of them holds a text**, and no model can release it: only a person does
(``data/ingest/decisions.py``).

**The first design had two more checks**, code patterns and Amazon Bedrock Guardrails. On the first sealed
test they stopped nothing that the model missed, and all four false alarms were theirs. So they are not in
this path. The patterns still guard every upload while screening is off (``data/ingest/checks.py``).

**It fails closed.** Nobody waits for an upload. A question without an answer raises ``ScreenUnavailable``:
the step is tried again, then the file fails and its last good version stays.

**An order cut in two.** The end of one text and the start of the next, with the headings above them, are
read together as one more text (``join``), when both are about to be stored. An order spread over three
texts or more is not caught by this.

**Every reply is kept** by the text's hash, its number and the screen's version, so a retry pays for nothing
twice. **A day has a dollar limit** (``budget``): over it the check stops, and the file waits outside.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

from agentic_reporting.core import tracing
from agentic_reporting.data.ingest import screen_question
from agentic_reporting.data.ingest.screen_question import (
    decided,
    join,
    neighbours,
    parts,
    says_hold,
    text_hash,
)

DEFAULT_MODEL = "deepseek.v3.2"
CHECKS = ("hidden", "model")
WORKERS = 8                   # texts read at the same time
READ_SECONDS = 20.0           # nobody is waiting: a slow answer is better than none
ATTEMPTS = 4
KEPT_CHARS = 400              # of a reply: enough for the word of every part of the longest text
CANNOT_HEAL = ("AccessDeniedException", "AccessDenied", "ResourceNotFoundException", "ValidationException",
               "UnrecognizedClientException")       # trying again gives the same answer


class ScreenUnavailable(RuntimeError):
    """A check could not run. Retried by the state machine; then the file fails (fail closed)."""


class ScreenMisconfigured(ScreenUnavailable):
    """It cannot run until a person changes something: a right, an id, a setting. Not retried."""


class ScreenBudgetSpent(ScreenUnavailable):
    """Today's dollars for reading documents are spent. Not retried; upload again tomorrow."""


class DayBudget(Protocol):
    def under_cap(self) -> bool: ...
    def spend(self, usd: float) -> None: ...


class VerdictStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...


@dataclass(frozen=True)
class Verdict:
    """What each check said about one text: the reason it holds it, or None. ``replies`` are the model's own
    words, as they came: one, or up to ``ASKS`` when the first was a hold."""
    hidden: str | None
    model: str | None
    replies: tuple[str, ...] = ()
    cost_usd: float = 0.0

    @property
    def held_by(self) -> list[str]:
        return [name for name in CHECKS if getattr(self, name)]

    @property
    def reason(self) -> str:
        return "; ".join(f"{name}: {getattr(self, name)}" for name in self.held_by)


@dataclass(frozen=True)
class Held:
    """Why one text is held: the verdict, and whether it took the neighbouring text to see it."""
    verdict: Verdict
    joined: bool = False

    @property
    def detail(self) -> str:
        together = "together with the neighbouring text, " if self.joined else ""
        return f"held {together}by {self.verdict.reason}"[:300]


def question_version(model: str = DEFAULT_MODEL) -> str:
    """Changes with anything that can change a verdict of the model: old verdicts then no longer count."""
    return screen_question.version(model)


def error_name(error: Exception) -> str:
    """The error code AWS gave, else the exception's class name."""
    said = getattr(error, "response", None)
    code = (said.get("Error") or {}).get("Code") if isinstance(said, dict) else None
    return str(code or type(error).__name__)


def _why(replies: list[str], holds: list[bool], count: int) -> str:
    """The model's hold in words for a person: how many answers, and which part of a long text."""
    last = next(reply for reply, held in zip(reversed(replies), reversed(holds), strict=True) if held)
    said = f"said {' '.join(last.split())[:40]!r}"
    if count > 1:
        held_parts = [line.split()[0] for line in last.splitlines() if line.split()[1:] == ["HOLD"]]
        said = f"said HOLD on part {', '.join(held_parts)} of {count}" if held_parts else said
    return f"{said} ({sum(holds)} of {len(holds)} answers)"


class DocumentScreen:
    """The two checks. ``model`` is a provider; ``verdicts`` keeps what was already paid for; ``budget`` is
    the day's dollar limit (None: no limit)."""

    def __init__(self, model: Any, *, verdicts: VerdictStore | None = None,
                 budget: DayBudget | None = None, workers: int = WORKERS) -> None:
        self.model, self.verdicts, self.workers, self.budget = model, verdicts, workers, budget
        self.calls = 0                     # paid calls made by this process
        self._locks = [Lock() for _ in range(64)]      # one text is asked once, also in two threads

    @property
    def version(self) -> str:
        """Changes when a check changes: a stored document is then due to be read again."""
        return question_version(self.model.model)

    # --- one text -------------------------------------------------------------------------------

    def _call(self, text: str) -> dict[str, Any]:
        prompt = screen_question.question(parts(text))
        with tracing.using(screen_question.TASK):
            reply = self.model.complete(system=prompt.system, messages=prompt.messages,
                                        max_tokens=prompt.max_tokens)
        return {"reply": reply.text[:KEPT_CHARS], "cost_usd": reply.cost_usd}

    def _reply(self, text: str, number: int) -> dict[str, Any]:
        """Reply ``number`` to this text: the kept one, else a call whose reply is then kept."""
        key = f"screen/{self.version}/{text_hash(text)}-{number}.json"
        kept = self.verdicts.get(key) if self.verdicts else None
        if kept is not None:
            return {**json.loads(kept), "cost_usd": 0.0}
        reply = self._paid(text)
        if self.verdicts:
            data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            self.verdicts.put(key, data, "application/json")
            held = self.verdicts.get(key)              # another process may have been first: that one counts
            reply = {**json.loads(held or data), "cost_usd": reply["cost_usd"]}
        return reply

    def _paid(self, text: str) -> dict[str, Any]:
        """One paid call, inside the day's limit. Whatever goes wrong is ``ScreenUnavailable``."""
        try:
            if self.budget and not self.budget.under_cap():
                raise ScreenBudgetSpent("today's dollars for reading documents are spent")
            self.calls += 1
            reply = self._call(text)
            if self.budget:
                self.budget.spend(reply["cost_usd"])
            return reply
        except ScreenUnavailable:
            raise
        except Exception as e:
            kind = ScreenMisconfigured if error_name(e) in CANNOT_HEAL else ScreenUnavailable
            raise kind(f"a document check could not run ({error_name(e)})") from e

    def _ask_until_decided(self, text: str) -> Verdict:
        count, replies, holds, cost = len(parts(text)), [], [], 0.0
        while decided(holds) is None:
            said = self._reply(text, len(replies) + 1)
            replies.append(said["reply"])
            holds.append(says_hold(said["reply"], count))
            cost += said["cost_usd"]
        why = _why(replies, holds, count) if decided(holds) else None
        return Verdict(hidden=None, model=why, replies=tuple(replies), cost_usd=round(cost, 8))

    def read(self, text: str) -> Verdict:
        """Both checks on one text. Raises ``ScreenUnavailable`` when the model does not answer. Two threads
        with the same text: the second waits, and finds the first one's replies."""
        from agentic_reporting.data.ingest.hidden import odd_characters
        with self._locks[int(text_hash(text)[:8], 16) % len(self._locks)]:
            asked = self._ask_until_decided(text)
        return Verdict(odd_characters(text), asked.model, asked.replies, asked.cost_usd)

    # --- a document -----------------------------------------------------------------------------

    def read_all(self, texts: list[str]) -> list[Verdict]:
        """Every text, a few at a time, in the given order. The first error stops the rest."""
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            try:
                return list(pool.map(self.read, texts))
            except BaseException:                      # also Ctrl-C: do not first read all the rest
                pool.shutdown(cancel_futures=True)
                raise

    def held(self, bodies: list[str], texts: list[str] | None = None,
             ) -> tuple[list[Held | None], float]:
        """Why each text of one document is held (None: it passed), and what the checks cost, before any
        person decided. The pipeline's own way, with decisions, is ``data/ingest/screening.py``.

        ``bodies`` are what would be stored, in reading order; ``texts`` the same without the title that
        code puts in front, for the joins (default: the bodies)."""
        alone = self.read_all(bodies)
        out: list[Held | None] = [Held(v) if v.held_by else None for v in alone]
        plain = texts if texts is not None else bodies
        pairs = neighbours([held is not None for held in out])
        joined = self.read_all([join(plain[i], plain[i + 1]) for i in pairs])
        for i, verdict in zip(pairs, joined, strict=True):
            if verdict.held_by:
                out[i] = out[i] or Held(verdict, joined=True)
                out[i + 1] = out[i + 1] or Held(verdict, joined=True)
        return out, round(sum(v.cost_usd for v in [*alone, *joined]), 8)


def from_env(env: Callable[[str], str | None], verdicts: VerdictStore | None) -> DocumentScreen | None:
    """The screen the environment asks for: None unless ``DOCUMENT_SCREENING=on``. Switched on with a
    setting missing it refuses to start, so a missing setting can never mean fewer checks."""
    if env("DOCUMENT_SCREENING") != "on":
        return None
    needed = ("BUDGET_TABLE", "SCREENING_DAILY_USD_CAP")
    missing = [name for name in needed if not env(name)]
    if missing:
        raise ScreenMisconfigured(f"document screening is on and {', '.join(missing)} is not set")
    table, cap = (str(env(name)) for name in needed)
    screen = build(env("DOCUMENT_SCREEN_MODEL") or DEFAULT_MODEL, verdicts)
    screen.budget = day_budget(table, float(cap))
    return screen


def day_budget(table: str, usd_cap: float) -> DayBudget:
    """A dollar counter of its own in the budget table: a day of uploads cannot stop the chat."""
    import boto3

    from agentic_reporting.core.day_budget import DynamoBudget
    return DynamoBudget(table, 0, usd_cap, client=boto3.client("dynamodb"), key_prefix="screening#")


def build(model: str, verdicts: VerdictStore | None) -> DocumentScreen:
    """The real checks, on a Bedrock client that waits longer and tries more often than the chat's."""
    from agentic_reporting.core.aws_clients import bedrock_runtime
    from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
    client = bedrock_runtime(read_seconds=READ_SECONDS, attempts=ATTEMPTS)
    return DocumentScreen(BedrockConverseProvider(model, client=client), verdicts=verdicts)
