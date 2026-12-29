"""Drafting the ticket: code picks which one (``records.choose_ticket``), a model writes its opening.

    START > draft > check > END
              ^       |
              +-------+   once, with the problems quoted

The model writes the title and the opening. Code adds the sentence about the part and what is asked
(``facts.body_of``). A draft that still fails after that one repair is not used: code writes the opening
too (``facts.template``), and ``ProposedAction.draft_refused`` says so in plain words. A model that is not
there, or that gives no usable reply, ends the same way. A network error goes up: the step runs again.
"""

from __future__ import annotations

import json
import logging
import textwrap
from dataclasses import dataclass
from functools import cache
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from agentic_reporting.agents.action.draft_check import problems
from agentic_reporting.agents.action.facts import (
    body_of,
    brief,
    facts_of_case,
    most_opening_sentences,
    template,
)
from agentic_reporting.agents.investigation import playbook
from agentic_reporting.core import progress, prompts, tracing
from agentic_reporting.core.providers.base import Provider, ProviderUnavailable
from agentic_reporting.workflows.tower.records import (
    DRAFT_TITLE_CHARS,
    Case,
    ProposedAction,
    TicketChoice,
    choose_ticket,
)

TICKET_PROMPT = prompts.load("action", "ticket")
MAX_TOKENS = 400
MOST_DRAFTS = 2                         # the first one and one repair
FACTS_MARKER = "FACTS:"
REPAIR_MARKER = "REPAIR:"
NOT_USED = "The model's draft was not used: {why}. Code wrote this text from the facts."
NO_REPLY = "it gave no usable reply"
WHY_CHARS = 200                         # what fits into ``ProposedAction.draft_refused``
log = logging.getLogger(__name__)


class TicketDraft(BaseModel):
    """What the model returns. Loose on purpose: ``draft_check`` says in plain words what is wrong."""
    title: str = Field(description="one line")
    opening: str = Field(description="what happened, in short sentences")


@dataclass(frozen=True)
class Job:
    """What one run of the graph works on; it does not change while the graph runs."""
    case: Case
    choice: TicketChoice
    writer: Provider


class State(TypedDict, total=False):
    """What the graph has so far: the last draft and its model, what is wrong with it, how many were made."""
    draft: TicketDraft | None
    model: str
    problems: list[str]
    drafts: int


def propose(case: Case, writer: Provider) -> Case:
    """The case with its proposed ticket; closed as ``no_action`` when no ticket fits."""
    if case.finding is None:
        raise ValueError("a case without a finding gets no ticket")
    choice = choose_ticket(case.kind, case.finding, case.review.verdict if case.review else None)
    if choice is None:
        return case.changed(status="close", closed_as="no_action")
    job = Job(case, choice, writer)
    end = _graph().invoke({"drafts": 0}, {"configurable": {"job": job}})
    return case.changed(action=_action(job, end))


@cache
def _graph() -> Any:
    graph = StateGraph(State)
    graph.add_node("draft", _draft)
    graph.add_node("check", _check)
    graph.add_edge(START, "draft")
    graph.add_edge("draft", "check")
    graph.add_conditional_edges("check", _next, ["draft", END])
    return graph.compile()


def _draft(state: State, config: RunnableConfig) -> State:
    """One model call: the first draft, or the repair with the problems quoted."""
    job, made = config["configurable"]["job"], state["drafts"] + 1
    system = prompts.fill(TICKET_PROMPT, cause_words=", ".join(playbook.load().rules.cause_words),
                          title_chars=DRAFT_TITLE_CHARS,
                          max_sentences=most_opening_sentences(job.case, job.choice))
    try:
        with progress.stage("draft_ticket"), tracing.using(TICKET_PROMPT):
            reply = job.writer.complete(system=system, max_tokens=MAX_TOKENS, schema=TicketDraft,
                                        messages=[{"role": "user", "content": _message(job, state)}])
    except (ValueError, ProviderUnavailable) as error:          # no usable reply: the template is used
        log.warning("ticket draft: no usable reply: %s", type(error).__name__)
        return {"draft": None, "drafts": MOST_DRAFTS, "problems": [NO_REPLY]}
    return {"draft": reply.parsed, "model": reply.model, "drafts": made}


def _message(job: Job, state: State) -> str:
    text = f"{FACTS_MARKER}\n{json.dumps(brief(job.case), ensure_ascii=False)}"
    if draft := state.get("draft"):
        text += (f"\n\n{REPAIR_MARKER} your last draft was refused: {json.dumps(state['problems'])}\n"
                 f"The last draft: {draft.model_dump_json()}\nWrite it again and fix every problem.")
    return f"{text}\n\nReturn the JSON object only."


def _check(state: State, config: RunnableConfig) -> State:
    job, draft = config["configurable"]["job"], state["draft"]
    if draft is None:
        return {}
    with progress.stage("check"):
        return {"problems": problems(draft.title, draft.opening, job.case, job.choice)}


def _next(state: State) -> str:
    return "draft" if state["problems"] and state["drafts"] < MOST_DRAFTS else END


def _action(job: Job, end: State) -> ProposedAction:
    """The proposed ticket: the model's opening when it passed, else code's own, and code's sentences."""
    refused = ""
    if end["problems"]:
        why = textwrap.shorten("; ".join(end["problems"]), WHY_CHARS, placeholder=" and more")
        refused = NOT_USED.format(why=why)
        title, opening = template(job.case)
    else:
        title, opening = end["draft"].title, end["draft"].opening
    return ProposedAction(**job.choice.model_dump(), title=title,
                          body=body_of(job.case, job.choice, opening), facts=facts_of_case(job.case),
                          model=end.get("model", job.writer.model), prompt_hash=TICKET_PROMPT.hash,
                          draft_refused=refused)
