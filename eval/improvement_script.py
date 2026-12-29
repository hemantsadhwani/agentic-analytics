"""The scripted model of ``improvement_proof --fake``: it knows the planted fault and plays every part.

It is no test of a model. It answers a case with the case's own ``sample``, or with the fault's
``bad_reply`` while the planted text is in the prompt. As the team, it names the right file, turns the
first symptom into the new test, and puts the good text back. ``Script`` can make it play badly, so that
the tests see the proof count a miss and the gate stop a bad fix.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from agentic_reporting.agents.improvement.cases import KNOWN, Case, read_cases, uses
from agentic_reporting.agents.improvement.diagnose import FileChoice, Finding
from agentic_reporting.agents.improvement.fix import FixReply
from agentic_reporting.agents.improvement.gate import HIDDEN
from agentic_reporting.agents.improvement.group import GroupTitle
from agentic_reporting.agents.improvement.write_test import NewTest
from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.sales_chat.sql_writer import SQLAnswer
from agentic_reporting.core.prompts import ROOT
from agentic_reporting.core.providers import LLMResponse
from eval.improvement_faults import Fault


@dataclass(frozen=True)
class Script:
    """How the scripted team behaves; by default it does everything right."""

    wrong_file: str | None = None       # the diagnosis names this file
    put_instead: str | None = None      # the fix puts this text in the place of the planted one


class ScriptedModel:
    """A provider with the ``complete`` of the real ones. No network, $0."""

    name, model = "fake", "scripted"

    def __init__(self, fault: Fault, script: Script | None = None) -> None:
        self.fault, self.script = fault, script or Script()
        self.known = read_cases(ROOT / KNOWN / fault.agent)
        folders = [folder for base in (KNOWN, HIDDEN) for folder in sorted((ROOT / base).iterdir())]
        self.cases = [*fault.symptoms, *[case for folder in folders for case in read_cases(folder)]]
        self.parts = {GroupTitle: self._name, FileChoice: self._choose, Finding: self._find,
                      NewTest: self._test, FixReply: self._fix}

    def complete(self, *, system: str, messages: list[dict[str, Any]], max_tokens: int,
                 schema: type[BaseModel]) -> LLMResponse:
        """One scripted reply of the wanted type."""
        message = str(messages[-1]["content"])
        play = self.parts.get(schema)
        reply = play() if play else self._case_reply(schema, system + message, message)
        size = len(system) + len(message)
        return LLMResponse(text=reply.model_dump_json(), parsed=reply, provider=self.name, model=self.model,
                           input_tokens=size // 4, output_tokens=20, cost_usd=size / 1e8,
                           structured_mode="native", latency_ms=100)

    # --- the agent under test ---

    def _case_reply(self, schema: type[BaseModel], words: str, message: str) -> BaseModel:
        """The case's good reply; the bad one while the planted text is there and the case shows it."""
        symptom = any(case.input in message for case in self.fault.symptoms)
        if symptom and self.fault.bad_reply and self._planted() in " ".join(words.split()):
            return as_reply(schema, self.fault.bad_reply)
        case = next(one for one in self.cases if one.input in message)
        return as_reply(schema, str(case.sample))

    def _planted(self) -> str:
        """The first words of the planted text up to a {place}, which code fills."""
        return " ".join(self.fault.put.split("{")[0].split())

    # --- the improvement team ---

    def _name(self) -> GroupTitle:
        return GroupTitle(name="the same rule is broken again")

    def _choose(self) -> FileChoice:
        return FileChoice(files=[self.script.wrong_file or self.fault.file])

    def _find(self) -> Finding:
        return Finding(fault=self.fault.kind, file=self.script.wrong_file or self.fault.file,
                       description="One line of this file asks for the thing that fails.")

    def _test(self) -> NewTest:
        symptom = self.fault.symptoms[0]
        like = next(case for case in self.known if uses(case, self.fault.file) and _same_setup(case, symptom))
        return NewTest(like=like.id, input=symptom.input, checks=symptom.checks,
                       why="It shows the broken rule on another input.")

    def _fix(self) -> FixReply:
        put = self.script.put_instead if self.script.put_instead is not None else self.fault.find
        return FixReply(edits=[{"find": self.fault.put, "replace": put}], why="It puts the rule right.")


def _same_setup(one: Case, other: Case) -> bool:
    return (one.kind, one.system, one.instructions) == (other.kind, other.system, other.instructions)


def as_reply(schema: type[BaseModel], words: str) -> BaseModel:
    """``words`` as the wanted type: a JSON text as it stands, or a plain text in the right field."""
    if words.startswith("{"):
        return schema.model_validate(json.loads(words))
    if schema is SQLAnswer:
        return SQLAnswer(sql=words)
    return SectionDraft(text=words) if schema is SectionDraft else schema(text=words)
