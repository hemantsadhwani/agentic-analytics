"""Read a "why did it change" question by code, as the chat does, without answering it.

    question, gate = Reader(deps)("Why did total sales fall in December 2013?", None)

The chat's own front door is used (``chat.ask``): an order to the assistant inside the message is
dropped, the managed guardrail looks at it, spelling is corrected. Where the chat would start the
quick investigation, ``_Catcher`` takes the gate's reading instead. Every other question is refused
before the chat could answer it, so no answering model is asked.

One difference from the chat: words the product learned from its users (ADR-0046) are not read here.
A question with such a word is refused, as one with any unknown word.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting import chat
from agentic_reporting.forecast_chat import is_forecast_question
from agentic_reporting.investigate.gate import Gate, Reading, decide, is_why
from agentic_reporting.long_investigation.desk import Refused

NOT_WHY = ("Ask why one number changed between two periods, for example: \"Why did total sales fall in "
           "December 2013?\" The chat answers every other question.")


@dataclass
class _Catcher:
    """Stands where the chat's investigator stands. Always answers, so the chat stops there."""
    db: Any
    question: str = ""
    gate: Gate | None = None

    def __call__(self, question: str, g: Any, idx: Any, lr: Any, *, metric: str | None = None) -> Any:
        gate = decide(question, self.db, Reading(g, idx, lr), metric=metric)
        if gate.kind == "ask":
            return gate.answer
        if gate.kind == "no":
            return chat.ChatAnswer("refused", question, NOT_WHY)
        self.question, self.gate = question, gate
        return chat.ChatAnswer("answered", question, "")


@dataclass(frozen=True)
class Reader:
    db: Any
    sql_provider: Any
    answer_provider: Any

    def __call__(self, question: str, metric: str | None) -> tuple[str, Gate]:
        """The cleaned question and the gate's reading, or ``Refused`` with what to ask instead."""
        if not is_why(question) or is_forecast_question(question):
            raise Refused(422, "not_a_why_question", NOT_WHY)
        catcher = _Catcher(self.db)
        answer = chat.ask(question, self.db, self.sql_provider, self.answer_provider,
                          options=chat.AskOptions(metric=metric, investigator=catcher))
        if catcher.gate is None:
            raise Refused(422, answer.status, answer.text, options=[
                {key: str(value) for key, value in option.items() if key in ("label", "metric", "rephrase")}
                for option in answer.options])
        return catcher.question, catcher.gate
