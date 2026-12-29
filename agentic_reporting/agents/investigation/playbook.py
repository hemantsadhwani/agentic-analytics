"""The investigation's know-how, loaded from its skill folder (``skills/investigate-a-change``).

    pb = playbook.load()          # once per process (with the warm-up); cached
    pb.prompt("planner", catalogue=pb.catalogue())
    pb.rules.caps.model_calls     # 16

The playbook is procedural memory kept as data, in the format of the report skills (ADR-0017):

* ``SKILL.md``: for people and the catalog (``kind: playbook``). Never read here.
* ``agents.yaml``: the four agents (label, what each finds, when to use it, when not), the
  standard plan, the standard cuts, round 1's minimum (the standard splits, run by code in a
  sales task of its own), the standard follow-up and round 2's minimum.
* ``rules.yaml``: the caps, the per-agent task limits, the cause words, the data-gap threshold.
* ``prompts/``: the planner, follow-up, cut-picking, drill-picking and writer prompts.

What reaches a model: the five prompt files, the catalogue lines rendered from ``agents.yaml``
(label, finds, use_when, not_when) and, in the writer prompt, the cause-word list from
``rules.yaml``. Everything else is read by code only.

Every file is validated with typed models; a malformed playbook raises ``PlaybookError`` when
it is loaded, so the service fails at start-up, not on the first question.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agentic_reporting.agents.investigation.wire import AGENT_LABEL
from agentic_reporting.core.prompts import Prompt, short_hash
from agentic_reporting.data.schema_graph import ROOT

PLAYBOOK = ROOT / "skills" / "investigate-a-change"
PROMPTS = ("planner", "follow_up", "cuts", "drills", "writer")
AgentName = Literal["sales", "forecast", "documents", "relationships"]
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class PlaybookError(ValueError):
    """The playbook folder is missing a file, or a file does not validate."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentCard(_Strict):
    name: AgentName
    label: str
    finds: str
    use_when: str
    not_when: str


class StandardTask(_Strict):
    agent: AgentName
    ask: str = Field(min_length=3, max_length=160)


class Agents(_Strict):
    agents: list[AgentCard]
    standard_plan: list[StandardTask] = Field(min_length=1, max_length=6)
    standard_cuts: list[str] = Field(min_length=1)
    # round 1's minimum: one sales task code adds to every plan (planner.round1_minimum): the
    # first ``cuts_per_task`` standard cuts the scope allows, preset, no model call. The
    # planner's tasks and the analyst's picks add to it.
    round1_minimum: StandardTask | None = None
    standard_follow_up: list[StandardTask] = Field(default_factory=list, max_length=3)
    # round 2's minimum: code adds these when the follow-up model did not ask for them
    # (planner.follow_up; within the caps). "{mover}" in an ask is the mover's name.
    round2_minimum: list[StandardTask] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def _complete(self) -> Agents:
        names = [a.name for a in self.agents]
        if sorted(names) != sorted(AGENT_LABEL):
            raise ValueError(f"agents must be exactly {sorted(AGENT_LABEL)}, got {names}")
        for a in self.agents:
            if a.label != AGENT_LABEL[a.name]:
                raise ValueError(f"agent {a.name}: label {a.label!r} must be "
                                 f"{AGENT_LABEL[a.name]!r} (the page shows that label)")
        if not any(t.agent == "sales" for t in self.standard_plan):
            raise ValueError("the standard plan must hold a sales task")
        if self.round1_minimum is not None and self.round1_minimum.agent != "sales":
            raise ValueError("round1_minimum is a sales task (the standard splits)")
        if any(t.agent == "forecast" for t in self.standard_follow_up):
            raise ValueError("the standard follow-up may not ask the forecast again")
        if bad_min := [t.agent for t in self.round2_minimum if t.agent == "forecast"]:
            raise ValueError(f"round2_minimum may not ask the forecast again: {bad_min}")
        from agentic_reporting.agents.investigation.dims import catalogue
        known = {d.name for d in catalogue()}
        if bad := [c for c in self.standard_cuts if c not in known]:
            raise ValueError(f"standard_cuts not in specs/investigate.yaml: {bad}")
        return self


class Caps(_Strict):
    tasks_per_round: int = Field(ge=1, le=6)
    rounds: int = Field(ge=1, le=2)
    model_calls: int = Field(ge=1)
    usd: float = Field(gt=0)
    task_seconds: float = Field(gt=0)
    writer_start_seconds: float = Field(gt=0)
    hard_stop_seconds: float = Field(gt=0)
    daily_investigations: int = Field(ge=0)
    follow_up_tasks: int = Field(ge=0, le=4)
    cuts_per_task: int = Field(ge=1, le=3)
    drills_per_task: int = Field(ge=0, le=2)
    summary_sentences: int = Field(ge=1, le=5)

    @model_validator(mode="after")
    def _order(self) -> Caps:
        if not self.task_seconds <= self.writer_start_seconds < self.hard_stop_seconds:
            raise ValueError("want task_seconds <= writer_start_seconds < hard_stop_seconds")
        return self


class DataGap(_Strict):
    material_share: float = Field(gt=0, lt=1)


PlannerMode = Literal["when_needed", "always", "never"]


class PlannerRule(_Strict):
    """When the planner is asked, and when a part of a split stands out (``code_first``)."""
    mode: PlannerMode
    min_share: float = Field(gt=0, le=1)
    lead: float = Field(ge=0, le=1)
    baseline_parts: list[str] = Field(default_factory=list)


class Rules(_Strict):
    caps: Caps
    planner: PlannerRule
    per_agent: dict[AgentName, int]
    cause_words: list[str] = Field(min_length=1)
    link_words: list[str] = Field(default_factory=list)
    data_gap: DataGap

    @model_validator(mode="after")
    def _words(self) -> Rules:
        if any(not w.strip() for w in self.cause_words):
            raise ValueError("an empty cause word")
        clash = [w for w in self.link_words
                 if any(re.search(rf"\b{re.escape(c)}\b", w, re.I) for c in self.cause_words)]
        if clash:
            raise ValueError(f"link words that hold a cause word: {clash}")
        return self


class Playbook(BaseModel):
    """The loaded playbook. ``prompts`` are the files as they are; ``prompt`` fills their placeholders."""
    model_config = ConfigDict(frozen=True)

    path: Path
    agents: Agents
    rules: Rules
    prompts: dict[str, Prompt]

    def card(self, name: str) -> AgentCard:
        return next(a for a in self.agents.agents if a.name == name)

    def catalogue(self, available: dict[str, str] | None = None) -> str:
        """The agent catalogue as the planner reads it; ``available`` adds a status per agent."""
        out = []
        for a in self.agents.agents:
            line = (f"- {a.name} ({a.label}): finds {a.finds.strip()} Use when: "
                    f"{a.use_when.strip()} Not when: {a.not_when.strip()}")
            if available is not None:
                line += f" [{available.get(a.name, 'available')}]"
            out.append(line)
        return "\n".join(out)

    def prompt(self, name: str, **values: object) -> str:
        """A prompt with its ``{placeholders}`` filled. A missing value is an error."""
        text = self.prompts[name].text
        missing = sorted(set(_PLACEHOLDER.findall(text)) - set(values))
        if missing:
            raise PlaybookError(f"prompt {name}: no value for {missing}")
        return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text).strip()


def _yaml(path: Path) -> dict:
    if not path.is_file():
        raise PlaybookError(f"{path.parent.name}: missing {path.name}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise PlaybookError(f"{path}: must be a mapping")
    return data


def load_from(path: str | Path) -> Playbook:
    """Load and validate the playbook in ``path``. Raises ``PlaybookError``."""
    from agentic_reporting.agents.report.skills import read_card
    p = Path(path)
    card = p / "SKILL.md"
    if not card.is_file():
        raise PlaybookError(f"{p.name}: missing SKILL.md")
    c = read_card(card)
    if c.kind != "playbook" or c.name != p.name:
        raise PlaybookError(f"{p.name}: SKILL.md must say kind: playbook and name: {p.name}")
    prompts = {}
    for name in PROMPTS:
        f = p / "prompts" / f"{name}.md"
        if not f.is_file():
            raise PlaybookError(f"{p.name}: missing prompts/{name}.md")
        prompts[name] = Prompt("investigation", name, short_hash(f.read_bytes()),
                               f.read_text(encoding="utf-8"))
    extra = sorted(f.name for f in (p / "prompts").iterdir() if f.stem not in PROMPTS)
    if extra:
        raise PlaybookError(f"{p.name}: prompts nothing uses: {extra}")
    try:
        return Playbook(path=p, agents=Agents.model_validate(_yaml(p / "agents.yaml")),
                        rules=Rules.model_validate(_yaml(p / "rules.yaml")), prompts=prompts)
    except ValidationError as e:
        raise PlaybookError(f"{p.name}: {e}") from e


@lru_cache(maxsize=4)
def load(path: str | None = None) -> Playbook:
    """The shipped playbook (or the one at ``path``), loaded once per process."""
    return load_from(path or PLAYBOOK)
