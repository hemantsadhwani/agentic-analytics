"""Step 2, on AWS: put failures of the same kind together, then name each group. Code, then a model.

    groups = group(failures)              # the largest first
    named = name_group(model, groups[0])  # a few words by the model, or code's own words
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.agents.improvement.ask import Question, ask, problem_of
from agentic_reporting.agents.improvement.records import KEEP_TRACES, MAX_GROUP_NAME, Group
from agentic_reporting.core import prompts
from agentic_reporting.core.feedback_record import Feedback

NAME = prompts.load("improvement", "name_group")
MOST_GROUPS = 10
MOST_NAME_WORDS = 7


class GroupTitle(BaseModel):
    """The model's reply: a few words that name the group."""

    name: str = Field(description="at most seven plain words")


def group(failures: list[Feedback]) -> list[Group]:
    """One group for each agent, signal, reason and prompt hash; the largest first, at most ten."""
    parts: dict[tuple, list[Feedback]] = defaultdict(list)
    for failure in failures:
        parts[(failure.agent, failure.signal, failure.reason, failure.prompt)].append(failure)
    groups = [_group(members) for members in parts.values()]
    return sorted(groups, key=lambda one: (-one.count, one.id))[:MOST_GROUPS]


def _group(members: list[Feedback]) -> Group:
    first = members[0]
    traces = dict.fromkeys(member.trace_id for member in members if member.trace_id)
    what = [first.agent, first.signal, first.reason, first.prompt and first.prompt.model_dump()]
    key = hashlib.sha256(json.dumps(what).encode("utf-8")).hexdigest()[:12]
    return Group(id=f"g-{key}", agent=str(first.agent), signal=first.signal, reason=first.reason,
                 prompt=first.prompt, count=len(members), trace_ids=tuple(traces)[:KEEP_TRACES],
                 name=code_name(first))


def code_name(failure: Feedback) -> str:
    """The name of a group when no model gave one."""
    words = f"{failure.agent} {failure.signal} {failure.reason or ''}".replace("_", " ")
    return " ".join(words.split())[:MAX_GROUP_NAME]


def facts(one: Group) -> str:
    """The group as the models read it: codes and a count, nothing else."""
    return json.dumps(one.model_dump(mode="json", exclude={"id", "trace_ids", "name"}), indent=1)


def name_group(model: Any, one: Group) -> Group:
    """The group with the model's name, or with code's name when the model gave no good one."""
    def problems(reply: GroupTitle) -> list[str]:
        if len(reply.name.split()) > MOST_NAME_WORDS:
            return [f"at most {MOST_NAME_WORDS} words"]
        return problem_of(lambda: Group.model_validate({**one.model_dump(), "name": reply.name}))

    reply = ask(model, Question(NAME, facts(one), GroupTitle, max_tokens=60), problems)
    return Group.model_validate({**one.model_dump(), "name": reply.name}) if reply else one
