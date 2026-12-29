"""One model call of the improvement team: typed reply, checked by code, asked again when a check fails.

    reply = ask(model, Question(FIND_FAULT, text, Finding), check=problems)

``None`` means that no reply passed. The team then drops that group or that fix; it never goes on with
an unchecked reply.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from agentic_reporting.core import tracing
from agentic_reporting.core.prompts import Prompt

GEMMA = "google.gemma-3-12b-it"          # names groups and diagnoses
DEEPSEEK = "deepseek.v3.2"               # writes the test and the fix
Models = Mapping[str, Any]               # a provider for each of the two model names
TRIES = 2


@dataclass(frozen=True)
class Question:
    """What one call needs: the prompt, the facts below it, and the type of the reply."""

    prompt: Prompt
    text: str
    reply: type[BaseModel]
    max_tokens: int = 600


def ask(model: Any, question: Question, check: Callable[[Any], list[str]], tries: int = TRIES) -> Any | None:
    """The first reply without a problem, or None after ``tries`` calls."""
    text = question.text
    for _ in range(tries):
        reply, problems = _one_call(model, question, text, check)
        if not problems:
            return reply
        text = (f"{question.text}\n\nREPAIR: your last answer was refused: {json.dumps(problems)}\n"
                "Answer again and fix every problem.")
    return None


def _one_call(model: Any, question: Question, text: str,
              check: Callable[[Any], list[str]]) -> tuple[Any, list[str]]:
    try:
        with tracing.using(question.prompt):
            answer = model.complete(system=question.prompt.text, max_tokens=question.max_tokens,
                                    messages=[{"role": "user", "content": text}], schema=question.reply)
    except ValidationError as error:
        return None, [f"the reply did not fit: {error.errors()[0]['msg']}"]
    return answer.parsed, check(answer.parsed)


def problem_of(make: Callable[[], Any]) -> list[str]:
    """What is wrong when ``make`` builds a record; an empty list when it can be built."""
    try:
        make()
    except ValidationError as error:
        return [f"{'.'.join(str(step) for step in found['loc'])}: {found['msg']}" for found in error.errors()]
    except ValueError as error:
        return [str(error)]
    return []
