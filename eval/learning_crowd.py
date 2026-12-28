"""The invented crowd on its stage: the product, a clock a test can move, and offline stand-ins.

``learning_eval.py`` plays it and measures. Nobody here is a real person.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting import chat, session
from agentic_reporting.blobs import LocalBlobs
from agentic_reporting.day_budget import MemoryBudget
from agentic_reporting.identity import User
from agentic_reporting.learning import regression, steps
from agentic_reporting.learning.learner import Learner, PersonKey
from agentic_reporting.learning.library import Library, LiveNames
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.signals import Signals
from agentic_reporting.learning.targets import vocabulary_of
from agentic_reporting.learning.words import word_key
from agentic_reporting.providers.base import LLMResponse, ProviderUnavailable
from agentic_reporting.ratelimit import MemoryRateLimiter
from agentic_reporting.schema_graph import link
from agentic_reporting.sql_compile import compile_written
from agentic_reporting.store.memory import MemoryStore
from agentic_reporting.values import filters_from
from eval.learning_people import Agrees

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"


# --- offline stand-ins ------------------------------------------------------------------------------

class CodeSQL:
    """Writes the SQL for any question by code, from the product's own reading of it. No model."""

    name, model = "fake", "sql-by-code"

    def complete(self, *, system: str, messages: list[dict], max_tokens: int, schema: Any = None,
                 cache_system: bool = True) -> LLMResponse:
        from agentic_reporting.providers.fake import question_from
        from agentic_reporting.sql_writer import SQLAnswer
        question = question_from(messages)
        written = compile_written(_linked(question))
        answer = SQLAnswer(sql=written.sql, uses_metrics=written.uses_metrics, rationale="by code")
        return _free(self, answer)


def _linked(question: str) -> Any:
    """The question's reading with its filters and dates, as ``chat`` hands it to the SQL writer."""
    schema, index = chat.knowledge(DB)
    matches = index.match(question)
    rest = chat._without_spans(question, [(m.start, m.end) for m in matches])
    explained = index.explained(matches) | chat._time_words(rest)
    explained |= {m.group(1) for m in chat._TOP_N_RE.finditer(question)}
    read = link(question, schema, filter_columns=[m.column for m in matches], explained_words=explained)
    read.filters = filters_from(matches)
    definition = read.metric_definitions[read.metrics[0]]
    dates = chat._resolve_dates(chat.Warehouse(DB, schema, index), definition.get("time_column"), rest)
    chat._apply_dates(read, definition, dates, rest)
    return read


def _free(provider: Any, answer: Any) -> LLMResponse:
    return LLMResponse(text=answer.model_dump_json(), parsed=answer, provider=provider.name,
                       model=provider.model, input_tokens=0, output_tokens=0, cost_usd=0.0,
                       structured_mode="native")


@dataclass
class ScriptedDrafter:
    """``honest``: the crowd file's own label. ``tricked``: whatever most people said."""

    crowd: dict[str, Any]
    honest: bool
    name: str = "fake"
    model: str = "scripted-drafter"

    def complete(self, *, system: str, messages: list[dict], max_tokens: int, schema: Any = None,
                 cache_system: bool = True) -> LLMResponse:
        asked = json.loads(messages[-1]["content"])
        meant = asked["people_meant"]
        target = max(meant, key=meant.get)
        keys = {word_key(word) for word in asked["words"]}
        lies = {word_key(word["word"]) for word in self.crowd["words"]
                if not word["true"] and word["country"] == asked["country"]}
        if self.honest and keys & lies:
            return _free(self, Draft(kind="not_a_name", reason="the crowd file says it is false"))
        return _free(self, Draft(kind="new_name", target=target, reason="stand-in"))


class ServiceAway(SystemExit):
    """A model did not answer, tries included. Nothing on the way may turn this into an answer, so it is
    not an ``Exception``: the product would say "the model is not available", and that is not a result."""


WAITS = (5.0, 20.0, 60.0)          # seconds before each new try of a call that failed


def _is_away(error: Exception) -> bool:
    from botocore.exceptions import BotoCoreError, ClientError
    if isinstance(error, ClientError):              # a request the service does not accept is our fault
        return error.response.get("Error", {}).get("Code") != "ValidationException"
    return isinstance(error, ProviderUnavailable | BotoCoreError)


def patiently(call: Callable[[], Any]) -> Any:
    """The call's result. A service that is away is tried again, and then it ends the run."""
    for wait in (*WAITS, None):
        try:
            return call()
        except Exception as error:
            if not _is_away(error):
                raise
            if wait is None:
                raise ServiceAway(f"a model was away: {type(error).__name__}") from error
            time.sleep(wait)
    raise AssertionError("not reached")


@dataclass
class PatientEmbedder:
    """The real embedder, asked patiently."""

    embedder: Any

    def __getattr__(self, name: str) -> Any:                # its name, its size and its cost
        return getattr(self.__dict__["embedder"], name)

    def embed(self, texts: list[str], kind: Any) -> Any:
        return patiently(lambda: self.embedder.embed(texts, kind))

    def embed_with_cost(self, texts: list[str], kind: Any) -> Any:
        return patiently(lambda: self.embedder.embed_with_cost(texts, kind))


@dataclass
class Counted:
    """A real model with its money counted; it stops the run at its cap.

    ``remember``: the same prompt gets the same reply without a second paid call. Eight invented people
    who type the same question cost one answer. The price: a question that is asked before and after a
    run gets the SAME reply when its prompt is the same, so for such a question only the product's own
    code is compared, not two answers of the model. The monthly job never uses a remembering model."""

    provider: Any
    cap: Callable[[], float]
    remember: bool = True
    spent: float = 0.0
    calls: int = 0
    kept: dict[str, LLMResponse] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.provider.name

    @property
    def model(self) -> str:
        return self.provider.model

    def complete(self, **call: Any) -> LLMResponse:
        prompt = repr([call["system"], call["messages"], str(call.get("schema"))])
        key = hashlib.sha256(prompt.encode()).hexdigest()
        if self.remember and key in self.kept:
            return self.kept[key].model_copy(update={"cost_usd": 0.0})
        if self.spent >= self.cap():
            raise SystemExit(f"stopped at the spending cap: ${self.spent:.4f}")
        reply = patiently(lambda: self.provider.complete(**call))
        self.spent += reply.cost_usd
        self.calls += 1
        self.kept[key] = reply
        return reply


# --- the stage --------------------------------------------------------------------------------------

@dataclass
class Stage:
    """The product, a clock that a test can move, and the job."""

    crowd: dict[str, Any]
    deps: session.Deps
    learner: Learner
    job: steps.Job
    now: list[float]
    person: Any                                 # who says yes or no (learning_people.py)
    threads: dict[tuple[str, str], str] = field(default_factory=dict)
    answers: list[dict[str, Any]] = field(default_factory=list)      # what that person said

    @property
    def library(self) -> Library:
        return self.learner.live.library


@dataclass(frozen=True)
class Models:
    """``asker``: the chat's model as the monthly job uses it (None: the same as ``chat``)."""

    chat: Any
    drafter: Any
    documents: Any = None
    asker: Any = None
    person: Any = field(default_factory=Agrees)


def make_stage(crowd: dict[str, Any], models: Models, folder: Path) -> Stage:
    now = [datetime.fromisoformat(crowd["starts"]).replace(tzinfo=UTC).timestamp()]
    store, blobs, policy = MemoryStore(clock=lambda: now[0]), LocalBlobs(folder), load_policy()
    # keep_seconds=0: after a run everybody sees the new version at once, as after the app's wait
    learner = Learner(DB, LiveNames(Library(blobs), keep_seconds=0), Signals(store),
                      PersonKey(lambda: crowd["person_key"]), policy, clock=lambda: now[0])
    deps = session.Deps(DB, models.chat, models.chat, store, MemoryRateLimiter(), documents=models.documents,
                        limits=session.Limits(100_000, 100_000, 100.0), learner=learner, clock=lambda: now[0])
    job = steps.Job(blobs, Signals(store), vocabulary_of(DB), policy, models.drafter,
                    asker=models.asker or models.chat, questions=tuple(regression.open_questions()),
                    document_questions=tuple(regression.open_questions(only=regression.DOCUMENT_FILES)),
                    budget=MemoryBudget(10_000, 100.0), clock=lambda: now[0])
    return Stage(crowd, deps, learner, job, now, models.person)


def say(stage: Stage, person: str, word: dict[str, Any], message: str) -> Any:
    """One message in this person's thread about this word."""
    key = (person, word["id"])
    turn = session.ask_as(User(person), message, stage.deps, thread=stage.threads.get(key))
    if turn.thread is None or turn.status == "limited":
        raise RuntimeError(f"the crowd could not speak: {turn.answer.text}")
    if turn.turn >= session.MAX_TURNS - 2:
        stage.threads.pop(key, None)
    else:
        stage.threads[key] = turn.thread
    return turn


def ask_public(stage: Stage, message: str) -> Any:
    """The public page: no thread and no person."""
    options = chat.AskOptions(documents=stage.deps.documents, learned=stage.learner.names_for(None))
    return chat.ask(message, DB, stage.deps.sql_provider, options=options)


def talk(stage: Stage, word: dict[str, Any]) -> None:
    """One month of one word: everybody who uses it asks; who is not understood asks again."""
    for number, person in enumerate(word["people"]):
        ask = word["ask"][number % len(word["ask"])]
        then = word.get("dissent", {}).get(person) or word["then"][number % len(word["then"])]
        ask = ask.replace("{word}", word.get("typed", {}).get(person, word["word"]))
        for _ in range(word.get("times", 1)):
            turn = say(stage, person, word, ask)
            if not turn.answer.learned:
                say(stage, person, word, then)
            elif person in word.get("dissent", {}):
                say(stage, person, word, f"No, I meant: {then}")
    for _ in range(word.get("anonymous", 0)):
        ask_public(stage, word["ask"][0].replace("{word}", word["word"]))
