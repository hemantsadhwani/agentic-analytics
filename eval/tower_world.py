"""The whole control tower in one process, offline: for ``eval/tower_eval.py`` and the tower's tests.

    world = TowerWorld(sample(DB), DB)
    run = world.press("u:asha", "2013-06")       # one press of the replay button, to the end
    world.cases("u:asha")                        # every case, where it stopped

Real here: the watcher, the store, the steps, the state machine's own definition (the file Terraform
deploys, run by ``eval/state_machine.py``), the investigation team's code, the A2A call, the demand agent
with its worker and its rules on the sample store, the action agent, its rules and the tickets MCP server
with the built-in store. Stand-ins: the models (``Scripted``), the clock's waits and the tokens' signing key.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from agentic_reporting.agents.action.ticket_items import TicketItems
from agentic_reporting.agents.action.tickets_client import tickets_from_env
from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.agents.investigation.long.states import StepFunctions
from agentic_reporting.core.day_budget import MemoryBudget
from agentic_reporting.core.demand_review import Reviews
from agentic_reporting.core.demand_review.client import DemandAgent
from agentic_reporting.core.providers.base import ProviderUnavailable
from agentic_reporting.core.providers.testing import FakeProvider
from agentic_reporting.core.ratelimit import MemoryRateLimiter
from agentic_reporting.core.store import StateStore
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.core.tokens import TokenVerifier
from agentic_reporting.data.documents import Documents, load_chunks
from agentic_reporting.workflows.tower import handler, store
from agentic_reporting.workflows.tower.bench import Bench
from agentic_reporting.workflows.tower.caps import book_of
from agentic_reporting.workflows.tower.records import Case
from agentic_reporting.workflows.tower.replays import Replays
from agentic_reporting.workflows.tower.runs import Runs
from agentic_reporting.workflows.tower.views import ReplayStarted
from agentic_reporting.workflows.tower.watch import changed_months
from demand_agent.app import Deps
from demand_agent.devkeys import DevKeys
from demand_agent.door import Signin
from demand_agent.note import NoteFake
from demand_agent.taskstore import ReviewStore, SqliteTable
from demand_agent.worker import WorkerDeps, review
from eval.action_eval import GoodWriter
from eval.demand_sample import Sample
from eval.demand_wire import AGENT_URL, FunctionUrl
from eval.state_machine import StateMachine, definition
from forecasting.store import open_ro

MODULE = Path(__file__).resolve().parents[1] / "infra" / "modules" / "app"
DEFINITION, RETRY = MODULE / "tower.asl.json.tftpl", MODULE / "tower_retry.json"
AGENT_CLIENT, WEB_CLIENT, RESOURCE = "sales-assistant", "web", "tower-eval-demand"


def machine_definition() -> dict[str, Any]:
    """The state machine as Terraform would deploy it."""
    return definition(DEFINITION, function_arn="tower", step_seconds=330, run_seconds=7200,
                      retry=RETRY.read_text(encoding="utf-8"))


class Scripted:
    """The models, offline: a valid summary, no document cited, and a correct draft of a ticket. Any other ask
    fails, and the team then does what it does when a model is down. Each reply costs ``cost`` dollars."""

    name, model = "fake", "fake-investigator"

    def __init__(self, cost: float = 0.001) -> None:
        self.cost, self.asked, self._lock = cost, [], threading.Lock()

    def complete(self, **call: Any) -> Any:
        """The reply for the schema that is asked for."""
        role = call["schema"].__name__ if call.get("schema") else "text"
        with self._lock:
            self.asked.append(role)
        if role == "TicketDraft":
            return GoodWriter().complete(**call).model_copy(update={"cost_usd": self.cost})
        replies = {"Summary": {"text": "The change is concentrated in one place."},
                   "RagAnswer": {"found": False, "text": "", "citations": []}}
        if role not in replies:
            raise ProviderUnavailable(f"no reply for {role}")
        return FakeProvider([json.dumps(replies[role])], cost_per_call=self.cost).complete(**call)


class Tokens:
    """The sales assistant's tokens: one scope each, signed with a local key."""

    def __init__(self, keys: DevKeys) -> None:
        self.keys, self.asked = keys, []

    def token(self, scope: str) -> str:
        """A token with this one scope."""
        self.asked.append(scope)
        return self.keys.agent_token(AGENT_CLIENT, [f"{RESOURCE}/{scope}"])

    def drop(self, scope: str) -> None:
        """Nothing is kept."""


def demand_agent_here(made: Sample, db: Path, tokens: Tokens, state: StateStore) -> Reviews:
    """The caller's side of the demand agent, over the agent's own front door and worker."""
    keys, tasks = tokens.keys, ReviewStore(SqliteTable(":memory:"))
    worker = WorkerDeps(store=tasks, forecast_store=lambda: made.store, warehouse=lambda: db,
                        provider=NoteFake, retest=made.retest)
    signin = Signin(TokenVerifier(keys.issuer, AGENT_CLIENT, key_for=keys.key_for),
                    TokenVerifier(keys.issuer, WEB_CLIENT, key_for=keys.key_for), RESOURCE)
    network = FunctionUrl(Deps(store=tasks, dispatch=lambda task, trace: review(task, trace, worker),
                               signin=signin, token_url=f"{AGENT_URL}/token", resource=RESOURCE))
    http = httpx.Client(transport=network, base_url=AGENT_URL)
    return Reviews(DemandAgent(AGENT_URL, tokens, http), state)


class TowerWorld:
    """The tower and the demand agent, joined by their own wire format."""

    def __init__(self, made: Sample, db: Path) -> None:
        self.state, self.budget = MemoryStore(), MemoryBudget(1000, 5.0)
        self.model, self.tokens = Scripted(), Tokens(DevKeys())
        self.machine = StateMachine(machine_definition(), invoke=self._invoke)
        self.runs = Runs(self.state, StepFunctions("arn:tower", self.machine))
        self.before_step: Callable[[dict[str, Any]], None] = lambda payload: None
        self.after_step: Callable[[dict[str, Any]], None] = lambda payload: None
        chunks, _ = load_chunks(db)
        self.bench = Bench(
            state=self.state, runs=self.runs, forecasts=made.store, writer=self.model,
            tickets=tickets_from_env(self.state), tickets_today=TicketItems(self.state).today,
            ledger=Ledger(self.state, None, self.budget, book_of=lambda case: book_of(case.owner)),
            investigator=Investigator(db, self.model, docs=Documents(chunks, self.model),
                                      forecasts=str(made.store)),
            reviews=demand_agent_here(made, db, self.tokens, self.state), sleep=lambda seconds: None)
        self.replays = Replays(self.state, self.runs, lambda: _months(made.store), MemoryRateLimiter(),
                               self.budget)

    # --- running it ---------------------------------------------------------------------------------

    def _invoke(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The function behind every step. The two hooks let a test stop a worker before or after it."""
        self.before_step(payload)
        reply = handler.work(self.bench, payload)
        self.after_step(payload)
        return reply

    def press(self, owner: str, month: str | None = None) -> ReplayStarted:
        """One press of the replay button, and every run it starts, to the end."""
        started = self.replays.start(owner, month)
        self.finish()
        return started

    def finish(self) -> None:
        """Run every execution that was started and has not ended."""
        while running := [name for name, run in self.machine.executions.items() if run.status == "RUNNING"]:
            for name in running:
                self.machine.run(name)

    def cases(self, owner: str) -> list[Case]:
        """The cases of ``owner``, newest and biggest first."""
        return store.cases_of(self.state, owner)


def _months(path: Path) -> list[str]:
    forecasts = open_ro(path)
    try:
        return changed_months(forecasts)
    finally:
        forecasts.close()
