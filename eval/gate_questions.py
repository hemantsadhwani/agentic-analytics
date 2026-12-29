"""The questions of the release gate: a few per agent, and the code that asks them.

    questions = load_gate("sales_chat").questions        # agents/sales_chat/evals/gate.json
    problems = ask(questions, Bench(fake=True))          # {"Which road frame is the lightest?": []}

A gate file names cases of the golden sets, by question or by id; it never copies an answer. So a golden
set has one home, and the gate scores a case exactly as that set's own eval does. On top of that, the
gate wants the model's own text where a model writes one: an answer that code had to write because no text
of the model passed its check is safe for a reader, but it says that the prompt or the model got worse.
"""

from __future__ import annotations

import asyncio
import functools
import json
import tempfile
from argparse import Namespace
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from agentic_reporting.core import prompts
from eval import (
    action_eval,
    chat_eval,
    demand_agent_eval,
    forecast_chat_eval,
    investigate_eval,
    rag_eval,
    report_eval,
)

GATE_FILE = Path("evals") / "gate.json"
PROVIDER = "bedrock-converse"
REPORT = report_eval.GOLDEN_DIR / "sales_mbr.json"
HARD_CASES = investigate_eval.GOLDEN.with_name("investigate_hard_questions_adventureworks.json")
PRODUCT_ARM = "E"                    # code starts the standard splits, the planner adds (ADR-0045)
Problems = dict[str, list[str]]      # case -> what is wrong with it; [] when it is right


class GateError(Exception):
    """The gate cannot decide; nothing may be promoted."""


class Question(BaseModel):
    """One case: which eval asks it, and its question or id there."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    eval: str
    case: str


class GateFile(BaseModel):
    """One agent's ``gate.json``: its questions, or the eval that measures it instead. The second is for an
    agent that answers nobody and works on its own schedule, such as the improvement team."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    about: str
    questions: list[Question] = []
    measured_by: str | None = None

    @model_validator(mode="after")
    def _one_of_both(self) -> GateFile:
        if bool(self.questions) == bool(self.measured_by):
            raise ValueError("give questions, or name the eval in measured_by")
        return self


def load_gate(agent: str, root: Path = prompts.ROOT) -> GateFile:
    """The gate file of ``agent``; ``GateError`` when it has none, so a new agent cannot be forgotten."""
    path = prompts.agent_folder(agent, root) / GATE_FILE
    if not path.is_file():
        raise GateError(f"the agent {agent} has no gate questions: write {path}")
    try:
        return GateFile.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise GateError(f"{path}: {error}") from error


@dataclass
class Bench:
    """What the questions need, made once and only when a question needs it: the models (offline ones with
    ``fake``), the sample data and a forecast store with fixed numbers."""

    fake: bool

    @cached_property
    def folder(self) -> Path:
        """A temporary folder for stores and reports; it goes away with the bench."""
        self._folder = tempfile.TemporaryDirectory(prefix="release-gate-", ignore_cleanup_errors=True)
        return Path(self._folder.name)

    @cached_property
    def forecast_store(self) -> str:
        """The store with typed-in numbers that the forecast questions are written for."""
        from eval.fixture_store import build_store
        return str(build_store(self.folder / "forecast_store.sqlite"))

    @cached_property
    def product(self) -> investigate_eval.Env:
        """The product's own models, documents and forecasts, as the investigation eval builds them."""
        return investigate_eval.build_env(self.fake, self.forecast_store)

    @cached_property
    def demand(self) -> demand_agent_eval.Env:
        """The demand agent in this process, on a store that the real pipeline made from the sample data. The
        re-tests are that run's own; only the note's model is asked."""
        made = demand_agent_eval.fake_setup(None, demand_agent_eval.DB)
        model = functools.partial(demand_agent_eval.real_note_model, PROVIDER, None)
        return demand_agent_eval.Env(made.store, demand_agent_eval.DB, made.provider if self.fake else model,
                                     made.retest)


def ask(questions: list[Question], bench: Bench) -> Problems:
    """Ask every question; what is wrong with each, by its case."""
    found: Problems = {}
    for name in dict.fromkeys(question.eval for question in questions):
        if name not in ASKERS:
            raise GateError(f"no eval named {name!r}; the gate knows {', '.join(ASKERS)}")
        found |= ASKERS[name]([question.case for question in questions if question.eval == name], bench)
    return found


# --- one function per eval ----------------------------------------------------------------------------

def _ask_sql(cases: list[str], bench: Bench) -> Problems:
    golden = _golden(chat_eval.GOLDEN, "questions", "question")
    options = Namespace(url=None, fake=bench.fake, provider=PROVIDER, model=None)
    sql_model, answer_model, _ = chat_eval.make_providers(options, list(golden.values()))
    return {case: _sql_problems(chat_eval.run_one(_pick(golden, case), sql_model, answer_model))
            for case in cases}


def _sql_problems(result: dict[str, Any]) -> list[str]:
    problems = [] if result["behaved"] else [f"{result['status']}, not {result['expected_status']}"]
    problems += result.get("understood_why", [])
    if not result.get("correct", True):
        problems.append("the rows are not the expected ones")
    if result["check_ok"] is False:
        problems.append("no text of the model passed the number check")
    return problems


def _ask_forecast(cases: list[str], bench: Bench) -> Problems:
    golden = _golden(forecast_chat_eval.GOLDEN, "questions", "question")
    model = None if bench.fake else bench.product.sql_p
    found: Problems = {}
    for case in cases:
        question = _pick(golden, case)
        answer = forecast_chat_eval.run_one(question, bench.forecast_store, picker=model, writer=model)
        found[case] = forecast_chat_eval.score(question, answer)
    return found


def _ask_documents(cases: list[str], bench: Bench) -> Problems:
    from agentic_reporting.agents.sales_chat.chat import AskOptions
    from agentic_reporting.agents.sales_chat.chat import ask as ask_chat
    golden = _golden(rag_eval.GOLDEN, "questions", "question")
    options = AskOptions(documents=bench.product.docs)
    found: Problems = {}
    for case in cases:
        answer = ask_chat(case, rag_eval.DB, rag_eval._NoSQL(), rag_eval._NoSQL(), options=options)
        right = rag_eval.score(_pick(golden, case), answer, bench.fake)
        found[case] = [] if right else [f"{answer.status}: {answer.text[:200]}"]
    return found


def _ask_investigation(cases: list[str], bench: Bench) -> Problems:
    from agentic_reporting.agents.investigation.playbook import load
    golden = _golden(investigate_eval.GOLDEN, "cases", "id") | _golden(HARD_CASES, "cases", "id")
    chosen = [_pick(golden, case) for case in cases]
    env, events = bench.product, investigate_eval.Events()
    references = {case["id"]: investigate_eval.forecast_reference(env.store, case)
                  for case in chosen if case.get("reference")}
    scoring = investigate_eval.Scoring(events, load().rules.cause_words,
                                       investigate_eval.promotion_discounts(), references)
    investigate_eval.PROMO_DATES.update(investigate_eval.promotion_dates())
    events.install()
    try:
        results = [investigate_eval.run_one(env, PRODUCT_ARM, case, 1, scoring) for case in chosen]
    finally:
        events.uninstall()
    return {result["case"]: _investigation_problems(result, bench.fake) for result in results}


def _investigation_problems(result: dict[str, Any], fake: bool) -> list[str]:
    if result["error"]:
        return [result["error"]]
    if fake and result["kind"] == "answerable":        # the offline models do not investigate
        return [] if result["status"] == "answered" else [f"{result['status']}, not answered"]
    if result["label"] != "right":
        return [f"{result['label']}: {json.dumps(result['evidence'], default=str)[:300]}"]
    if result["answer_mode"] == "code":
        return ["no summary of the model passed its check"]
    return []


def _ask_report(cases: list[str], bench: Bench) -> Problems:
    """One monthly review is written; each section of it is one case."""
    from agentic_reporting.core.providers.fake import FactsFakeProvider
    golden = report_eval.load_golden(REPORT)
    sections = {section["id"]: section for section in golden["sections"]}
    data = report_eval.build_sample(golden["sample"], bench.folder / "data")
    writer = FactsFakeProvider() if bench.fake else bench.product.sql_p
    state = report_eval.run_once(golden, data, bench.folder / "report", writer)
    texts, sources = report_eval.parse_report(Path(state["published_path"]).read_text(encoding="utf-8"))
    return {case: _section_problems(_pick(sections, case), texts, sources, state) for case in cases}


def _section_problems(section: dict[str, Any], texts: dict[str, str], sources: dict[str, dict[str, float]],
                      state: dict[str, Any]) -> list[str]:
    heading = section["heading"]
    if section["id"] not in state["drafts"] or heading not in texts:
        return ["no draft of the model was kept"]
    problems = report_eval.section_number_problems(section, texts[heading], sources.get(heading, {}), state,
                                                   "gate")
    unsure = [mark["token"] for mark in state["unverified"] if mark["section"] == section["id"]]
    return problems + ([f"numbers without a source: {unsure}"] if unsure else [])


def _ask_demand(cases: list[str], bench: Bench) -> Problems:
    from forecasting.config import GATE_MIN_WAPE_GAIN
    golden, _ = demand_agent_eval.select(demand_agent_eval.load_cases(), bench.demand.store_path, "", None)
    by_id = {case["id"]: case for case in golden}

    async def run_all() -> list[dict[str, Any]]:
        return [await demand_agent_eval.run_case(bench.demand, _pick(by_id, case), 100 * GATE_MIN_WAPE_GAIN)
                for case in cases]
    return {result["case"]: _review_problems(result) for result in asyncio.run(run_all())}


def _review_problems(result: dict[str, Any]) -> list[str]:
    if result["label"] != "right":
        return [f"{result['label']}: {json.dumps(result['evidence'], default=str)[:300]}"]
    if result.get("note_source") == "code":
        return ["no note of the model passed its check"]
    return []


def _ask_action(cases: list[str], bench: Bench) -> Problems:
    golden = _golden(action_eval.CASES, "cases", "id")
    writer = action_eval.GoodWriter() if bench.fake else bench.product.sql_p
    found: Problems = {}
    for case in cases:
        row = _pick(golden, case)
        found[case] = action_eval.problems_of(row, action_eval.propose(action_eval.case_of(row), writer))
    return found


ASKERS: dict[str, Callable[[list[str], Bench], Problems]] = {
    "chat_eval": _ask_sql, "forecast_chat_eval": _ask_forecast, "rag_eval": _ask_documents,
    "investigate_eval": _ask_investigation, "report_eval": _ask_report, "demand_agent_eval": _ask_demand,
    "action_eval": _ask_action}


def _golden(path: Path, items: str, key: str) -> dict[str, dict[str, Any]]:
    """The cases of a golden file by their question or id."""
    return {case[key]: case for case in json.loads(path.read_text(encoding="utf-8"))[items]}


def _pick(golden: dict[str, dict[str, Any]], case: str) -> dict[str, Any]:
    if case not in golden:
        raise GateError(f"the gate names {case!r}, which its golden set no longer has")
    return golden[case]
