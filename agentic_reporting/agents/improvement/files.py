"""Which files the improvement team may read and change, and the one way to reach them.

    desk = Desk(root)
    desk.of_agent("investigation")      # its prompt files and spec files
    desk.read("specs/metrics.yaml")
    desk.write("specs/metrics.yaml", text)      # PathRefused for any other file

**The path rule.** A prompt (``agents/<agent>/prompts/*.md``, ``skills/<skill>/prompts/*.md``,
``demand_agent/prompts/*.md``) or a spec (``specs/*.yaml``), written with forward slashes, without ``..``
and not through a link. Python code, workflows, checks and test sets are out of reach.

**Some prompts and specs are locked all the same**, because a change there needs more than a passing test.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from agentic_reporting.core import agent_manifest, prompts

ALLOWED = re.compile(r"(?:agentic_reporting/agents/[a-z][a-z0-9_]*/prompts/[a-z][a-z0-9_]*\.md"
                     r"|skills/[a-z][a-z0-9-]*/prompts/[a-z][a-z0-9_]*\.md"
                     r"|demand_agent/prompts/[a-z][a-z0-9_]*\.md"
                     r"|specs/[a-z][a-z0-9_]*\.yaml)")
LOCKED = {
    "agentic_reporting/agents/improvement/": "the team does not change itself",
    "agentic_reporting/agents/sales_chat/prompts/read_request.md": "a tuned model was trained on these words",
    "agentic_reporting/agents/sales_chat/prompts/screen_": "the document screen passed a sealed test with it",
    "specs/documents.yaml": "it says who may read which documents",
    "specs/sales_tables.yaml": "Terraform makes the sales tables from it"}

# The spec files each agent reads. An agent that is not named here reads none.
SPECS = {"sales_chat": ("specs/metrics.yaml", "specs/entities.yaml"),
         "investigation": ("specs/investigate.yaml", "specs/metrics.yaml"),
         "report": ("specs/sales_mbr.yaml", "specs/ops_weekly.yaml", "specs/metrics.yaml")}
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


class PathRefused(ValueError):
    """The file is outside what the improvement team may touch."""


def check_path(path: str) -> str:
    """``path`` when the path rule allows it; ``PathRefused`` with the reason when not."""
    if not ALLOWED.fullmatch(path):
        raise PathRefused(f"{path!r} is not a prompt file or a spec file")
    for start, reason in LOCKED.items():
        if path.startswith(start):
            raise PathRefused(f"{path} is locked: {reason}")
    return path


def is_allowed(path: str) -> bool:
    """True when the path rule allows ``path``."""
    try:
        check_path(path)
    except PathRefused:
        return False
    return True


class Desk:
    """The prompt files and spec files of one copy of the repo."""

    def __init__(self, root: Path = prompts.ROOT) -> None:
        self.root = root.resolve()

    def _path(self, path: str) -> Path:
        full = self.root / check_path(path)
        if full.resolve() != full:
            raise PathRefused(f"{path} is a link to another place")
        return full

    def read(self, path: str) -> str:
        """The text of one file, with the same line endings on every system."""
        return self._path(path).read_text(encoding="utf-8")

    def write(self, path: str, text: str) -> None:
        """Replace the text of one file that is there already."""
        full = self._path(path)
        if not full.is_file():
            raise PathRefused(f"{path} does not exist: the team changes files, it makes none")
        full.write_text(text, encoding="utf-8", newline="\n")

    def hash(self, path: str) -> str:
        """The short hash of one file, as in a trace and in the release record."""
        return prompts.short_hash(self._path(path).read_bytes())

    def of_agent(self, agent: str) -> list[str]:
        """The files of one agent that the team may change: its prompts first, then its specs."""
        home = prompts.agent_folder(agent, self.root)
        if not (home / agent_manifest.MANIFEST).is_file():
            return []
        skills = agent_manifest.load_manifest(home).skills
        folders = [home / "prompts", *[self.root / "skills" / name / "prompts" for name in skills]]
        found = [path.relative_to(self.root).as_posix() for folder in folders
                 for path in sorted(folder.glob("*.md"))]
        found += [path for path in SPECS.get(agent, ()) if (self.root / path).is_file()]
        return [path for path in found if is_allowed(path)]

    def users_of(self, path: str) -> list[str]:
        """Every agent that reads this file: a change in it must hurt none of them."""
        agents = [folder.name for folder in agent_manifest.agent_folders(self.root)]
        return [agent for agent in agents if path in self.of_agent(agent)]


def content_problems(path: str, old: str, new: str) -> list[str]:
    """Why ``new`` cannot take the place of ``old``, before any case runs; an empty list when it can."""
    if not new.strip():
        return ["the file would be empty"]
    if path.endswith(".yaml"):
        return _spec_problems(old, new)
    lost = sorted(set(_PLACEHOLDER.findall(old)) ^ set(_PLACEHOLDER.findall(new)))
    return [f"code fills these {{places}}, so they must stay as they are: {', '.join(lost)}"] if lost else []


def _spec_problems(old: str, new: str) -> list[str]:
    """A spec must stay readable, with the same parts at the top."""
    try:
        parts = yaml.safe_load(new)
    except yaml.YAMLError as error:
        return [f"not correct YAML: {str(error).splitlines()[0]}"]
    if not isinstance(parts, dict) or list(parts) != list(yaml.safe_load(old)):
        return ["the parts at the top of the file must stay the same"]
    return []
