"""Step 3, on AWS: one agent for each group says what is wrong and in which file. It only reads.

    diagnoses = diagnose(groups, Evidence(desk, store), model, stamp)

    START -> one ``diagnose_one`` per group, at most 5 at once -> END        (LangGraph)

Each agent has three tools, and all three only read: one trace, the agent's prompts, the agent's specs.
It works in two short steps: it picks at most three files to read, then it says what is wrong.
"""

from __future__ import annotations

import hashlib
import json
import operator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from agentic_reporting.agents.improvement.ask import GEMMA, Question, ask, problem_of
from agentic_reporting.agents.improvement.collect import trace_of
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.group import facts
from agentic_reporting.agents.improvement.records import Diagnosis, FaultClass, Group
from agentic_reporting.core import prompts

CHOOSE = prompts.load("improvement", "choose_files")
FIND = prompts.load("improvement", "find_fault")
AT_ONCE = 5
MOST_FILES = 3
TRIES = 3                 # two more tries: without a good answer the whole group is lost
COPIED_WORDS = 6          # so many words in a row from a trace count as copied text


class FileChoice(BaseModel):
    """The model's first reply: which files it wants to read."""

    files: list[str] = Field(min_length=1, max_length=MOST_FILES,
                             description="paths from FILES, copied exactly")


class Finding(BaseModel):
    """The model's second reply: what is wrong, and where."""

    fault: FaultClass
    file: str = Field(description="one path from the files you read; empty when fault is not_in_files")
    description: str = Field(description="one or two short sentences in your own words, no quotation marks")


@dataclass(frozen=True)
class Evidence:
    """What a diagnosing agent may read: the files of the agents, and the Operations records."""

    desk: Desk
    store: Any


@dataclass(frozen=True)
class Stamp:
    """What every diagnosis of one run carries: the time and the release that was looked at."""

    at: datetime
    release: str


class State(TypedDict, total=False):
    """The groups that go in, and the diagnoses that come out."""

    groups: list[Group]
    diagnoses: Annotated[list[Diagnosis], operator.add]


class One(TypedDict):
    """The work of one agent."""

    group: Group


def diagnose(groups: list[Group], evidence: Evidence, model: Any, stamp: Stamp) -> list[Diagnosis]:
    """The diagnoses of all groups, in the order of the groups; a group without a good answer has none."""
    if not groups:
        return []
    settings = {"evidence": evidence, "model": model, "stamp": stamp}
    state = _graph().invoke({"groups": groups}, config={"configurable": settings, "max_concurrency": AT_ONCE})
    order = {one.id: place for place, one in enumerate(groups)}
    return sorted(state.get("diagnoses", []), key=lambda found: order[found.group.id])


def _graph() -> Any:
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(State)
    graph.add_node("diagnose_one", _node)
    graph.add_conditional_edges(START, _fan_out, ["diagnose_one"])
    graph.add_edge("diagnose_one", END)
    return graph.compile()


def _fan_out(state: State) -> list[Any]:
    from langgraph.types import Send
    return [Send("diagnose_one", {"group": one}) for one in state["groups"]]


def _node(state: One, config: RunnableConfig) -> dict[str, list[Diagnosis]]:
    settings = config["configurable"]
    found = diagnose_one(state["group"], settings["evidence"], settings["model"], settings["stamp"])
    return {"diagnoses": [found] if found else []}


def diagnose_one(group: Group, evidence: Evidence, model: Any, stamp: Stamp) -> Diagnosis | None:
    """What one agent says about one group, or None when no answer passed the checks."""
    files = evidence.desk.of_agent(group.agent)
    if not files:
        return None
    trace = _trace(group, evidence.store)
    chosen = _choose(group, files, trace, model)
    read = "\n\n".join(f"FILE {path}\n{evidence.desk.read(path)}" for path in chosen)
    text = f"FAILURES\n{facts(group)}\n\nTRACE\n{trace}\n\n{read}"

    def build(reply: Finding) -> Diagnosis:
        file = reply.file or None
        return Diagnosis(id=f"d-{_key(group, stamp)}", at=stamp.at, release=stamp.release, group=group,
                         fault=reply.fault, file=file, file_hash=evidence.desk.hash(file) if file else None,
                         description=reply.description, model=getattr(model, "model", GEMMA))

    def problems(reply: Finding) -> list[str]:
        if reply.file and reply.file not in chosen:
            return [f"file must be one of: {', '.join(chosen)}"]
        if copies(reply.description, trace):
            return ["description repeats the trace: say it in your own words"]
        return problem_of(lambda: build(reply))

    reply = ask(model, Question(FIND, text, Finding), problems, tries=TRIES)
    return build(reply) if reply else None


def _choose(group: Group, files: list[str], trace: str, model: Any) -> list[str]:
    """The files to read. The prompt that the failures name is always the first of them."""
    named = [path for path in files if group.prompt and path.endswith(f"/prompts/{group.prompt.name}.md")]
    text = f"FAILURES\n{facts(group)}\n\nTRACE\n{trace}\n\nFILES\n" + "\n".join(files)

    def problems(reply: FileChoice) -> list[str]:
        unknown = [path for path in reply.files if path not in files]
        return [f"not in FILES: {', '.join(unknown)}"] if unknown else []

    reply = ask(model, Question(CHOOSE, text, FileChoice, max_tokens=200), problems)
    wanted = reply.files if reply else files
    return list(dict.fromkeys([*named, *wanted]))[:MOST_FILES]


def _trace(group: Group, store: Any) -> str:
    """The first trace of the group that is still there, as JSON."""
    for trace_id in group.trace_ids:
        found = trace_of(store, trace_id)
        if found:
            return json.dumps(found.get("spans", []))
    return "none"


def copies(text: str, source: str) -> bool:
    """True when ``text`` repeats six words in a row from ``source``."""
    words, held = text.lower().split(), " ".join(source.lower().split())
    runs = (" ".join(words[start:start + COPIED_WORDS]) for start in range(len(words) - COPIED_WORDS + 1))
    return any(run in held for run in runs)


def _key(group: Group, stamp: Stamp) -> str:
    return hashlib.sha256(f"{group.id} {stamp.at.isoformat()}".encode()).hexdigest()[:12]
