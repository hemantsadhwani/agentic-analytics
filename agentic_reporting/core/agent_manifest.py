"""``agent.yaml``: one page per agent that says what it is for, what it may use and how it is tested.

    card = load_manifest(prompts.agent_folder("sales_chat"))
    card.limits.cost_usd, card.tools[0].access

    for card in all_manifests(): ...       # the Agents screen, the release record
    manifest_problems()                    # [] when every prompt and skill it names is there

The file only describes: no code reads its limits to stop a run. Every field but ``skills`` must be
there, and a field nobody defined is refused, so a spelling mistake is found at once.
``docs/guide/agent_yaml_template.yaml`` is the file to copy for a new agent.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from agentic_reporting.core import prompts

MANIFEST = "agent.yaml"
_SECOND_SENTENCE = re.compile(r"[.!?]\s+\S")

# The words of ADR-0045, cheapest first. Its last step, an agent that runs until its own stop rule,
# is not here: nothing like it is built.
Pattern = Literal["code or a template", "routing", "prompt chain", "parallel workflow",
                  "evaluator and repair", "plan-and-execute", "ReAct"]


class ManifestError(ValueError):
    """An ``agent.yaml`` is missing, cannot be read, or has a wrong field."""


def _one_sentence(text: str) -> str:
    if _SECOND_SENTENCE.search(text):
        raise ValueError("must be one sentence")
    return text


def _no_repeats(names: list[str]) -> list[str]:
    if len(names) != len(set(names)):
        raise ValueError("the same name stands here twice")
    return names


Words = Annotated[str, Field(min_length=1)]
Sentence = Annotated[Words, AfterValidator(_one_sentence)]
SkillFolder = Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_-]*$")]


class _Strict(BaseModel):
    """No unknown field, and no quiet change of type: "6" is not 6."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)


class ModelUse(_Strict):
    """One model the agent calls, and the work it does there."""

    id: Words
    used_for: Words


class Tool(_Strict):
    """One tool the agent may call; ``write`` means that it changes something."""

    name: Words
    access: Literal["read", "write"]


class Limits(_Strict):
    """The most that one run may take. ``cost_usd`` is "none" when no code stops a run at a number of
    dollars: a manifest shows no limit that nothing keeps. A comment in the file then says what applies."""

    steps: int = Field(gt=0)
    cost_usd: Annotated[float, Field(gt=0)] | Literal["none"]
    seconds: float = Field(gt=0)


class EvalGoal(_Strict):
    """The questions that test the agent, and the share it must get right (0.9 is 90%)."""

    set: Words
    pass_mark: float = Field(gt=0, le=1)


class Contact(_Strict):
    """Somebody the agent talks to: over shared state, MCP, A2A or files."""

    who: Words
    how: Literal["state", "mcp", "a2a", "files"]


class AgentManifest(_Strict):
    """Everything one ``agent.yaml`` says."""

    name: Words
    job: Sentence
    owner: Words
    pattern: list[Pattern] = Field(min_length=1)
    models: list[ModelUse] = Field(min_length=1)
    prompts: Annotated[list[Words], AfterValidator(_no_repeats)]
    tools: list[Tool]
    limits: Limits
    eval: EvalGoal
    talks_to: list[Contact]
    skills: Annotated[list[SkillFolder], AfterValidator(_no_repeats)] = []

    @model_validator(mode="after")
    def _has_words(self) -> AgentManifest:
        """Every agent gives a model some words: in its own prompt files, or in a skill it runs."""
        if not self.prompts and not self.skills:
            raise ValueError("prompts: name a prompt file, or a skill that holds the prompts")
        return self


def _in_words(error: ValidationError) -> str:
    """Every wrong field with its reason, on one line."""
    return "; ".join(f"{'.'.join(str(step) for step in found['loc'])}: {found['msg']}"
                     for found in error.errors())


def load_manifest(folder: Path) -> AgentManifest:
    """Read and check the ``agent.yaml`` of the agent in ``folder``."""
    path = folder / MANIFEST
    if not path.is_file():
        raise ManifestError(f"{path} is missing")
    try:
        manifest = AgentManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as error:
        raise ManifestError(f"{path} is not correct YAML: {error}") from error
    except ValidationError as error:
        raise ManifestError(f"{path}: {_in_words(error)}") from error
    if manifest.name != folder.name:
        raise ManifestError(f"{path}: name: says {manifest.name!r}, but the folder is {folder.name!r}")
    return manifest


def _is_agent(folder: Path) -> bool:
    """A folder is an agent once it has a manifest or prompts; before that it holds only code."""
    return (folder / MANIFEST).is_file() or (folder / "prompts").is_dir()


def agent_folders(root: Path = prompts.ROOT) -> list[Path]:
    """The folder of every agent in the repo at ``root``, in the order of their names."""
    inside = prompts.agent_folder("any", root).parent
    folders = [folder for folder in inside.glob("[a-z]*") if _is_agent(folder)]
    apart = [root / name for name in prompts.SEPARATE_AGENTS if (root / name).is_dir()]
    return sorted(folders + apart, key=lambda folder: folder.name)


def all_manifests(root: Path = prompts.ROOT) -> list[AgentManifest]:
    """The checked manifest of every agent that has one."""
    return [load_manifest(folder) for folder in agent_folders(root) if (folder / MANIFEST).is_file()]


def manifest_problems(root: Path = prompts.ROOT) -> list[str]:
    """Where manifests do not match the prompt files and the skill folders; an empty list when all is well."""
    problems: list[str] = []
    for folder in agent_folders(root):
        if not (folder / MANIFEST).is_file():
            problems.append(f"{folder.name}: {MANIFEST} is missing")
            continue
        manifest = load_manifest(folder)
        problems += _prompt_problems(folder, set(manifest.prompts))
        problems += [f"{folder.name}: {MANIFEST} names the skill {skill}, but skills/{skill}/ is missing"
                     for skill in manifest.skills if not (root / "skills" / skill).is_dir()]
    return problems


def _prompt_problems(folder: Path, named: set[str]) -> list[str]:
    written = {path.stem for path in (folder / "prompts").glob("*.md")}
    missing = [f"{folder.name}: {MANIFEST} names the prompt {name}, but prompts/{name}.md is missing"
               for name in sorted(named - written)]
    unnamed = [f"{folder.name}: prompts/{name}.md is not named in {MANIFEST}"
               for name in sorted(written - named)]
    return missing + unnamed
