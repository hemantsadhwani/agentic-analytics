"""Shared pieces for the investigation tests (ADR-0035): AdventureWorks, scripted providers,
an investigator over them. Offline only: ``FakeProvider`` scripts, the fake embedder."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from agentic_reporting.core.providers.testing import FakeProvider

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"
DEC = "Why did total sales fall in December 2013?"
Q1 = "Why did reseller sales jump in Q1 2013?"
JUNE = "Why did total units fall in June 2013?"
RESELLER_NOTE = "data_note:adventureworks:reseller-data-ends-on-29-november-2013"


class RoleFake:
    """One provider object for every investigation decision, as in production, scripted per
    role: each schema name (Plan, CutPicks, DrillPicks, FollowUp, Summary, RagAnswer) has its
    own ``FakeProvider(scripted=[...])``. Tasks run on several threads at once, so one shared
    script would be consumed in a race; a script per role keeps each test deterministic."""

    name = "fake"
    model = "fake-planner"

    def __init__(self, cost_per_call: float = 0.0, **scripts: list[Any]) -> None:
        self.fakes = {k: FakeProvider(v, model="fake-planner", cost_per_call=cost_per_call)
                      for k, v in scripts.items()}
        self._lock = threading.Lock()
        self.asked: list[str] = []

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema: Any = None, cache_system: bool = True) -> Any:
        role = schema.__name__ if schema is not None else "text"
        with self._lock:
            self.asked.append(role)
            fake = self.fakes.get(role)
            if fake is None or not fake.scripted:
                raise RuntimeError(f"no script left for {role}")
            return fake.complete(system=system, messages=messages, max_tokens=max_tokens,
                                 schema=schema, cache_system=cache_system)

    def calls(self, role: str) -> list[dict]:
        return self.fakes[role].calls if role in self.fakes else []


def j(**kw: Any) -> str:
    return json.dumps(kw)


def plan(*tasks: tuple[str, str], reasoning: str = "Where, whether expected, what was recorded.") -> str:
    return j(reasoning=reasoning, tasks=[{"agent": a, "ask": q} for a, q in tasks])


STANDARD_TASKS = (("sales", "Which channels account for the change?"),
                  ("forecast", "Did the forecast expect it?"),
                  ("documents", "What was recorded in the two periods?"))


def cuts(*names: str) -> str:
    return j(reasoning="Channel first, then products.", cuts=list(names))


def drills(*pairs: tuple[str, str]) -> str:
    return j(reasoning="One part stands out.", drills=[{"inside": i, "cut": c} for i, c in pairs])


def follow(*tasks: tuple[str, str, str]) -> str:
    return j(reasoning="Look inside the biggest mover.",
             tasks=[{"agent": a, "mover": m, "ask": q} for a, m, q in tasks])


def summary(text: str) -> str:
    return j(text=text)


def rag(*ids: str, text: str = "These were recorded.") -> str:
    return j(found=bool(ids), text=text if ids else "", citations=list(ids))


def documents(provider: Any = None, indexed: bool = False) -> Any:
    """The documents route over AdventureWorks: every chunk, the given provider; and with
    ``indexed`` a fake-embedder index in memory (so ``DocIndex.retrieve`` runs)."""
    from agentic_reporting.agents.sales_chat.chat import Documents, documents_for
    if indexed:
        return documents_for(AW, "retrieve", provider, "fake")
    from agentic_reporting.data.documents import load_chunks
    chunks, _ = load_chunks(AW)
    return Documents(chunks, provider)


def investigator(planner: Any, **kw: Any) -> Any:
    """In mode ``always`` unless a test says otherwise: most tests script the planner's own path
    (the product's mode, ``when_needed``, is in test_investigate_code_first.py)."""
    from agentic_reporting.agents.investigation.investigator import Investigator
    kw.setdefault("planner_mode", "always")
    return Investigator(AW, planner, **kw)


def ask(question: str, inv: Any = None, **kw: Any) -> Any:
    from agentic_reporting.agents.sales_chat import chat
    sql_p, ans_p = chat.get_providers("fake", AW)
    return chat.ask(question, AW, sql_p, ans_p, options=chat.AskOptions(investigator=inv, **kw))


def gate_for(question: str, metric: str | None = None) -> Any:
    from agentic_reporting.agents.investigation.gate import Reading, decide
    from agentic_reporting.agents.sales_chat.chat import _time_words, _without_spans, knowledge
    from agentic_reporting.data.schema_graph import link
    g, idx = knowledge(AW)
    m = idx.match(question)
    rest = _without_spans(question, [(x.start, x.end) for x in m])
    lr = link(question, g, metric=metric, filter_columns=[x.column for x in m],
              explained_words=idx.explained(m) | _time_words(rest))
    return decide(question, AW, Reading(g, idx, lr), metric=metric)


def make_run(question: str, planner: Any, **kw: Any) -> Any:
    """A prepared run (scope, totals, gaps, meter, board), as the investigator builds it."""
    from agentic_reporting.agents.investigation.investigator import prepare
    run, _, why = prepare(investigator(planner, **kw), gate_for(question), question)
    assert run is not None, why
    return run
