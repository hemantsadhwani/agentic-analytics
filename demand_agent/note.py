"""The note: at most three sentences for the demand planner, written by a model and checked by code.

The same pattern as the investigation's summary (``agentic_reporting/agents/investigation/writer.py``),
in small:

1. one model call. The prompt (``prompts/note.md``) gets ONLY the facts code computed, as
   JSON: never any text from the request;
2. a code check, no model: every number is one of the review's figures, rounded as the
   reasons round them; no cause words; nothing said to be changed; nothing said to be inside
   the band (the review exists because it was not); the verdict's own phrase is there and no
   other verdict is named; at most 3 sentences and 80 words;
3. if it fails, one repair call with the problems quoted, then the check again;
4. if that fails too, or the model cannot be reached, the note is the code-written reasons,
   joined (``note_source="code"``). A review never waits on a model.

Model calls, tokens and cost are counted from each response (``LLMResponse.cost_usd`` is the
provider's own estimate from the repo's price table, ``agentic_reporting/core/providers/pricing.py``).

``NoteFake`` is the offline model of local mode, the tests and ``--fake`` evals: it writes a
correct note from the facts, so the model path and the check run with no network and $0.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

import agentic_reporting.core.prompts as prompts
import agentic_reporting.core.tracing as tracing
from agentic_reporting.core.providers import LLMResponse
from demand_agent import rules
from demand_agent.events import short_error

NOTE_PROMPT = prompts.load("demand_agent", "note")
NOTE_TOKENS = 300
_NUMBER = re.compile(r"(?<![\w.])[-+−]?\d[\d,]*(?:\.\d+)?")
_END = re.compile(r"[.!?](?=\s|$)")


class Note(BaseModel):
    text: str = Field(description="the note: at most three plain sentences")


@dataclass
class Written:
    text: str
    source: str                         # "model" | "code"
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    attempts: list[dict[str, Any]] = field(default_factory=list)


def sentences(text: str) -> int:
    t = text.strip()
    return len(_END.findall(t)) + (0 if not t or t[-1] in ".!?" else 1)


def _number_problems(text: str, allowed: set[str]) -> list[str]:
    """Each number in the note that is not one of the review's figures."""
    problems = []
    for token in _NUMBER.findall(text):
        if token.lstrip("+-−").replace(",", "") not in allowed:
            problems.append(f"the number {token} is not one of the review's figures")
    return problems


def _wording_problems(low: str) -> list[str]:
    """A cause given, a change claimed, or the actual said to be inside the band."""
    problems = []
    for word in rules.CAUSE_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", low):
            problems.append(f'it gives a cause ("{word}")')
    if any(re.search(pattern, low) for pattern in rules.CHANGE_WORDS):
        problems.append("it says something was or will be changed; the agent changes nothing")
    if any(re.search(pattern, low) for pattern in rules.INSIDE_WORDS):
        problems.append("it says the actual was within or inside the band; it fell outside it")
    return problems


def _verdict_problems(low: str, verdict: str) -> list[str]:
    """The verdict's own phrase missing, or another verdict named."""
    problems = []
    if rules.PHRASES[verdict] not in low:
        problems.append(f'it does not say the verdict "{rules.PHRASES[verdict]}"')
    for other, pattern in rules.NAMES.items():
        if other != verdict and re.search(pattern, low):
            problems.append(f'it names another verdict ("{rules.PHRASES[other]}")')
    return problems


def _length_problems(text: str) -> list[str]:
    """Too many sentences or too many words."""
    problems = []
    sentence_count = sentences(text)
    if sentence_count > rules.NOTE_MAX_SENTENCES:
        problems.append(f"{sentence_count} sentences; at most {rules.NOTE_MAX_SENTENCES}")
    word_count = len(text.split())
    if word_count > rules.NOTE_MAX_WORDS:
        problems.append(f"{word_count} words; at most {rules.NOTE_MAX_WORDS}")
    return problems


def check_note(text: str, verdict: str, allowed: set[str]) -> list[str]:
    """The problems with a note, in plain words; [] if it may be shown."""
    if not text.strip():
        return ["the note is empty"]
    low = text.lower()
    return (_number_problems(text, allowed) + _wording_problems(low)
            + _verdict_problems(low, verdict) + _length_problems(text))


def system_prompt(verdict: str) -> str:
    """The note prompt with this verdict's phrase in it."""
    filled = prompts.fill(NOTE_PROMPT, max_sentences=rules.NOTE_MAX_SENTENCES,
                          max_words=rules.NOTE_MAX_WORDS, verdict_phrase=rules.PHRASES[verdict],
                          cause_words=", ".join(f'"{w}"' for w in rules.CAUSE_WORDS))
    return filled + "\n"           # the line break the measured prompt ended with; the loader drops it


def write_note(provider: Any, facts: dict[str, Any], verdict: str, allowed: set[str],
               fallback: list[str]) -> Written:
    """One call, the check, one repair with the problems quoted, then the code's lines."""
    system = system_prompt(verdict)
    user = ("FACTS:\n" + json.dumps(facts, ensure_ascii=False)
            + "\n\nReturn the note as JSON only.")
    out = Written(text="", source="code")
    previous, problems = "", []
    for attempt in range(2):
        content = user if not attempt else (
            user + "\n\nREPAIR: your previous note was rejected: " + json.dumps(problems)
            + f"\nPrevious note: {previous}\nWrite it again, fixing every problem.")
        try:
            with tracing.using(NOTE_PROMPT):
                resp = provider.complete(system=system, max_tokens=NOTE_TOKENS, schema=Note,
                                         messages=[{"role": "user", "content": content}])
        except Exception as exc:  # noqa: BLE001  a model failure never fails the review
            out.attempts.append({"error": short_error(exc)})
            break
        out.calls += int(getattr(resp, "api_calls", 1) or 1)
        out.input_tokens += resp.input_tokens
        out.output_tokens += resp.output_tokens
        out.cost_usd += float(resp.cost_usd or 0.0)
        if not isinstance(resp.parsed, Note):
            out.attempts.append({"error": "no note returned"})
            break
        text = " ".join(resp.parsed.text.split())
        problems = check_note(text, verdict, allowed)
        out.attempts.append({"text": text, "problems": problems})
        if not problems:
            out.text, out.source = text, "model"
            return out
        previous = text
    out.text = " ".join(fallback)
    return out


def fake_note(f: dict[str, Any]) -> str:
    """A correct note from the facts alone (what a good model should write)."""
    first = (f"The {f['month']} forecast was {f['forecast_units']:,} units and the actual was "
             f"{f['actual_units']:,}, {f['miss_pct']:.1f}% {f['direction']}.")
    second = (f"That miss is {f['times_typical']:.1f} times the typical one-month miss on this "
              "series." if f.get("times_typical") else f"The best other model is {f['best_other']}.")
    return f"{first} {second} Verdict: {f['verdict_phrase']}."


class NoteFake:
    """An offline provider that answers the note prompt correctly. No key, no network, $0."""

    name = "fake"
    model = "fake-note"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema: type[BaseModel] | None = None, cache_system: bool = True) -> LLMResponse:
        self.calls += 1
        content = str(messages[-1]["content"])
        facts = json.loads(content.split("FACTS:\n", 1)[1].split("\n\nReturn", 1)[0])
        note = Note(text=fake_note(facts))
        return LLMResponse(text=note.model_dump_json(), parsed=note, provider=self.name,
                           model=self.model, input_tokens=(len(system) + len(content)) // 4,
                           output_tokens=len(note.text) // 4, cost_usd=0.0,
                           structured_mode="native")
