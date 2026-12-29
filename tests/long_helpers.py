"""A whole long investigation in this process, for the tests (ADR-0049). Offline.

    world = World()
    job = world.start("asha", FALL)       # through the desk, as the API does
    world.run(job)                        # the REAL definition, by eval/state_machine.py

Real code: the desk, every step, the agents, the checker, the writer, the store interface, the
definition Terraform deploys. Stand-ins: the models (scripted, one fixed answer for each role),
S3 Vectors (``MemoryVectors``), the sign-in service (a dict), the clock (stands still).
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from investigate_helpers import AW, RoleFake, summary

from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.agents.investigation.long import cases as past
from agentic_reporting.agents.investigation.long import desk as desks
from agentic_reporting.agents.investigation.long import rules, steps
from agentic_reporting.agents.investigation.long.access import StaticDirectory
from agentic_reporting.agents.investigation.long.bench import Bench
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.agents.investigation.long.question import Reader
from agentic_reporting.agents.investigation.long.records import Job, Records
from agentic_reporting.agents.investigation.long.states import StepFunctions
from agentic_reporting.agents.sales_chat.chat import get_providers
from agentic_reporting.core.chat_limits import Limits
from agentic_reporting.core.day_budget import MemoryBudget
from agentic_reporting.core.identity import User
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.data import query as data
from agentic_reporting.data.embeddings import FakeEmbedder
from agentic_reporting.data.vectors_memory import MemoryVectors
from eval.state_machine import StateMachine, definition

ROOT = Path(__file__).resolve().parent.parent
DEFINITION = ROOT / "infra" / "modules" / "app" / "long_investigation.asl.json.tftpl"
FALL = "Why did Bikes sales in Europe fall in June 2012?"                      # one country holds it
SPREAD = "Why did total units of Components grow in January 2013?"             # no part stands out
NOW = 1_800_000_000.0
HOURS = 26                                                                    # Terraform's long_running


def spec() -> dict[str, Any]:
    """The deployed definition, with this test's numbers."""
    return definition(DEFINITION, function_arn="arn:long", step_seconds=330, parallel=4,
                      job_seconds=HOURS * 3600)


class MemoryBlobs:
    """Files in a dict, with the calls of ``blobs``."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, content_type: str) -> str:
        self.files[key] = data
        return key

    def get(self, key: str) -> bytes | None:
        return self.files.get(key)


def steady(cost: float = 0.0004, **more: list[Any]) -> RoleFake:
    """Models that always say the same for a role, so a step done twice asks and gets the same."""
    scripts = {"Summary": [summary("The change sits in one part.")] * 200, **more}
    return RoleFake(cost_per_call=cost, **scripts)


PEOPLE = {"asha": {"sales"}, "ben": {"sales"}, "carl": {"other"}}


@dataclass
class World:
    """Everything one deployment holds. ``wrap`` puts something between the code and its stores
    (the crash tests)."""
    planner: Any = None
    readers: tuple[str, ...] = ("all",)
    limits: rules.LongRules | None = None
    wrap: Callable[[str, Any], Any] = lambda name, thing: thing  # noqa: E731  (a default, not a name)
    docs: Any = None
    budget: Any = None
    store: Any = None                      # another back end than memory
    inline_bytes: int = 200_000            # results above this go to the files, as to S3

    def __post_init__(self) -> None:
        self.now = NOW
        self.limits = self.limits or rules.load()
        self.planner = self.planner or steady()
        self.budget = self.budget or MemoryBudget(10_000, 100.0)
        self.raw_store = self.store or MemoryStore(self.clock)
        self.raw_blobs, self.vectors = MemoryBlobs(), MemoryVectors()
        store, blobs = self.wrap("store", self.raw_store), self.wrap("blobs", self.raw_blobs)
        index = past.CaseIndex(self.wrap("vectors", self.vectors), "bucket", "cases-test", FakeEmbedder())
        self.directory = StaticDirectory({name: set(groups) for name, groups in PEOPLE.items()})
        self.machine = StateMachine(spec(), self.step)
        states = StepFunctions("arn:machine", self.wrap("states", self.machine))
        self.cases = past.Cases(store, index, self.limits, self.clock)
        recs = Records(store, self.limits, self.clock)
        ledger = Ledger(store, blobs, self.wrap("budget", self.budget), clock=self.clock,
                        inline_bytes=self.inline_bytes)
        self.bench = Bench(recs, ledger, Investigator(AW, self.planner, docs=self.docs), self.directory,
                           self.limits, cases=self.cases, data_readers=lambda: list(self.readers),
                           clock=self.clock)
        self.desk = desks.Desk(recs, ledger, self.directory, states, self.limits, cases=self.cases,
                               limits=Limits(), data_readers=lambda: list(self.readers), clock=self.clock)
        self.read = Reader(AW, *get_providers("fake", AW))
        self.invoked: list[dict[str, Any]] = []

    def clock(self) -> float:
        return self.now

    def step(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The Lambda. Another bench object each time: nothing may live in a worker."""
        self.invoked.append(payload)
        return steps.run_step(replace(self.bench), payload)

    # --- people ---------------------------------------------------------------------------------------

    def caller(self, name: str) -> desks.Caller:
        """Somebody with a valid token. The token's groups are empty on purpose: nobody may trust them."""
        return desks.Caller(User(name, name=name.title()), f"{name}-login")

    def start(self, name: str = "asha", question: str = FALL) -> str:
        return self.desk.start(self.caller(name), question, None, self.read).id

    def run(self, job_id: str) -> Any:
        return self.machine.run(job_id)

    def view(self, name: str, job_id: str) -> Any:
        return self.desk.view(self.caller(name), job_id)

    def finished(self, name: str = "asha", question: str = FALL) -> str:
        """A job from its start to its answer."""
        job_id = self.start(name, question)
        self.run(job_id)
        assert self.progress(job_id, name)["status"] == "done"
        return job_id

    def new_data(self, path: Path) -> None:
        """New sales went live: from now on a fresh worker opens ``path``."""
        self.bench.investigator = replace(self.bench.investigator, db=path)

    # --- looking inside --------------------------------------------------------------------------------

    def job(self, job_id: str, name: str = "asha") -> Job:
        found = self.bench.records.job(f"u:{name}", job_id)
        assert found is not None
        return found

    def progress(self, job_id: str, name: str = "asha") -> dict[str, Any]:
        return self.bench.records.progress(self.job(job_id, name))

    def answer(self, job_id: str, name: str = "asha") -> dict[str, Any]:
        done = self.bench.ledger.read(self.job(job_id, name), "write")
        assert done is not None
        return done.out

    def everything(self) -> dict[str, Any]:
        """All that is stored, for comparing two worlds. Running times are left out: they are
        measured, not worked out. So is the hash in a file's name, which covers them; a file a dead
        worker left behind is then the same file as the one that counts."""
        items = {" ".join(ident): _timeless(json.loads(body))
                 for ident, (body, _) in self.raw_store._items.items()}
        files = {_no_hash(key): len(data) if key.endswith(".sqlite") else _timeless(json.loads(data))
                 for key, data in self.raw_blobs.files.items()}
        return {"items": items, "files": files, "vectors": sorted(self.vectors._rows),
                "budget": {day: dict(counts) for day, counts in self.budget.days.items()}}


def _no_hash(file_name: str) -> str:
    return file_name.rsplit("-", 1)[0]


def _timeless(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _no_hash(held) if key == "blob" else _timeless(held)
                for key, held in value.items() if key != "ms"}
    return [_timeless(item) for item in value] if isinstance(value, list) else value


def fixed_ids(monkeypatch: Any) -> None:
    """Job ids that count up, so two worlds give their jobs the same names."""
    numbers = iter(range(1, 10_000))
    monkeypatch.setattr(desks, "new_id", lambda now: f"long-{next(numbers):04d}")


def remember_queries(monkeypatch: Any) -> None:
    """Run each SQL query once for the whole test. The data never changes, and the crash tests run
    the same investigation a hundred times."""
    kept: dict[Any, Any] = {}
    real = data.run_query

    def run_query(*args: Any, **named: Any) -> Any:
        key = repr((args, sorted(named.items())))
        if key not in kept:
            kept[key] = real(*args, **named)
        return copy.deepcopy(kept[key])

    for module in list(sys.modules.values()):
        if getattr(module, "run_query", None) is real:
            monkeypatch.setattr(module, "run_query", run_query)

