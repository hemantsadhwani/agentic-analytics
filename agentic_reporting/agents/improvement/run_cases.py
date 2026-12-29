"""Run eval cases on one copy of the repo: the same cases before a fix and after it.

    runner = Runner(root, db, models)
    outcomes = runner.run(cases)
    [outcome.id for outcome in outcomes if outcome.passed]

A ``call`` case sends an agent's prompt files, as they stand in that copy, to the model that the agent
uses. It is one call: the product's own second try and its fallback to code are left out, because they
would hide a bad prompt.
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA, Models
from agentic_reporting.agents.improvement.cases import Case, ReplyKind, failures
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.spec_reading import SpecReader
from agentic_reporting.agents.investigation.tasks import Plan
from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.report.skills import join_prompt
from agentic_reporting.agents.sales_chat.rag import RagAnswer
from agentic_reporting.agents.sales_chat.sql_writer import SQLAnswer

AT_ONCE = 5
MAX_TOKENS = 900
MODEL_OF = {"investigation": DEEPSEEK}      # its plan and its summary; every other agent writes with Gemma


class Text(BaseModel):
    """A reply that is only text, as the investigation's summary and the demand agent's note are."""

    text: str


REPLIES: dict[ReplyKind, type[BaseModel]] = {"text": Text, "cited_text": SectionDraft, "document": RagAnswer,
                                             "sql": SQLAnswer, "plan": Plan}


@dataclass(frozen=True)
class Outcome:
    """What one case gave: the output, every check that failed, and what the call took."""

    id: str
    output: str
    failures: tuple[str, ...]
    cost_usd: float = 0.0
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        """True when every check passed."""
        return not self.failures


class Runner:
    """Runs cases with the files of the repo copy at ``root``."""

    def __init__(self, root: Path, db: Path, models: Models) -> None:
        self.desk, self.db, self.models = Desk(root), db, models

    def run(self, cases: list[Case]) -> list[Outcome]:
        """The outcome of every case, in the order given."""
        reader = SpecReader(self.desk.root, self.db)            # new for each run: a fix changes the specs
        with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            calls = {case.id: pool.submit(self._call, case) for case in cases if case.kind == "call"}
            return [calls[case.id].result() if case.kind == "call" else _read(reader, case) for case in cases]

    def _call(self, case: Case) -> Outcome:
        model = self.models[MODEL_OF.get(case.agent, GEMMA)]
        try:
            answer = model.complete(system=self.system_text(case), max_tokens=MAX_TOKENS,
                                    messages=[{"role": "user", "content": self.message_text(case)}],
                                    schema=REPLIES[case.reply])
        except ValidationError:
            return Outcome(case.id, "", ("the reply did not fit its type",))
        output = words_of(answer.parsed)
        found = failures(case.checks, output, f"{case.input} {' '.join(case.values.values())}")
        return Outcome(case.id, output, tuple(found), answer.cost_usd, answer.latency_ms / 1000)

    def system_text(self, case: Case) -> str:
        """The prompt of the case with its {places} filled."""
        text = self.desk.read(str(case.system)).rstrip("\n")
        for name, value in case.values.items():
            text = text.replace("{" + name + "}", value)
        return text

    def message_text(self, case: Case) -> str:
        """The instructions of the case, if it has any, and its input."""
        if not case.instructions:
            return case.input
        own, *style = [self._instruction(path) for path in case.instructions]
        return f"Instruction: {join_prompt(own, ' '.join(style))}\n{case.input}"

    def _instruction(self, path: str) -> str:
        """A prompt file, or one section's prompt in a report spec (``specs/sales_mbr.yaml#summary``)."""
        file, _, section = path.partition("#")
        text = self.desk.read(file)
        if not section:
            return text
        sections = {part["id"]: part["prompt"] for part in yaml.safe_load(text)["sections"]}
        return sections[section]


def _read(reader: SpecReader, case: Case) -> Outcome:
    try:
        output = reader.question(case.input) if case.kind == "question" else reader.cut(case.input)
    except (ValueError, KeyError, sqlite3.Error) as error:       # a spec that the product cannot use
        return Outcome(case.id, "", (f"the specs cannot be read: {type(error).__name__}",))
    return Outcome(case.id, output, tuple(failures(case.checks, output, case.input)))


def words_of(reply: BaseModel) -> str:
    """The part a person reads, or the whole reply as JSON when it is not a text."""
    if isinstance(reply, SQLAnswer):
        return reply.sql
    if isinstance(reply, Text | SectionDraft):
        return reply.text
    return reply.model_dump_json()
