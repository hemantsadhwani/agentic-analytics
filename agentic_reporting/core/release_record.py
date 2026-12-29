"""The release record: which prompts, models, scores and specs one version of the product holds.

    python -m agentic_reporting.core.release_record            # write it, then commit it
    python -m agentic_reporting.core.release_record --check    # fail when it is out of date (CI)

It works like the code map: the file is generated, committed, and CI builds it again to compare. The
deploy copies it into ``release.json`` and adds what only a deploy knows (the commit, the images).
The file lies inside the package, so the running service can show it.

A score is measured by the release gate, which leaves ``agents/<agent>/evals/score.json``. The
record says ``score_is_current: false`` when a prompt or a model changed after that measurement.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agentic_reporting.core import agent_manifest, prompts

RECORD = Path("agentic_reporting") / "release_record.json"
SCORE = Path("evals") / "score.json"
RELEASE_VARIABLE = "AR_RELEASE"          # tracing.py reads the same one
NO_RELEASE = "local"


class RecordError(ValueError):
    """The record cannot be built: no agent, a prompt nobody names, or a wrong score file."""


class EvalScore(BaseModel):
    """What the release gate measured for one agent, and what it measured it with."""

    model_config = ConfigDict(extra="forbid", strict=True)

    score: float = Field(ge=0, le=1)
    measured_on: str
    prompts: dict[str, str]
    models: list[str]


def current_release() -> str:
    """The release this process runs, such as ``release-abc1234``; ``local`` outside a deploy."""
    return os.environ.get(RELEASE_VARIABLE, "").strip() or NO_RELEASE


def build_record(root: Path = prompts.ROOT) -> dict[str, Any]:
    """The record of the repo at ``root``, built from its files."""
    problems = agent_manifest.prompt_problems(root)
    if problems:
        raise RecordError("; ".join(problems))
    folders = agent_manifest.agent_folders(root)
    if not folders:
        raise RecordError(f"no agent was found under {root}")
    return {"agents": {folder.name: _agent(folder) for folder in folders},
            "specs": _specs_hash(root / "specs")}


def _agent(folder: Path) -> dict[str, Any]:
    """One agent's part of the record."""
    manifest = agent_manifest.load_manifest(folder)
    hashes = {name: prompts.read_prompt(folder, name).hash for name in manifest.prompts}
    models = [model.id for model in manifest.models]
    measured = _score(folder)
    is_current = measured is not None and measured.prompts == hashes and measured.models == models
    return {"prompts": hashes, "models": models,
            "eval": {"set": manifest.eval.set,
                     "pass_mark": manifest.eval.pass_mark,
                     "score": measured.score if measured else None,
                     "measured_on": measured.measured_on if measured else None,
                     "score_is_current": is_current}}


def _score(folder: Path) -> EvalScore | None:
    """The last measured score of an agent, or None when it was never measured."""
    path = folder / SCORE
    if not path.is_file():
        return None
    try:
        return EvalScore.model_validate_json(path.read_bytes())
    except ValidationError as error:
        raise RecordError(f"{path}: {error}") from error


def _specs_hash(folder: Path) -> str:
    """One hash over the name and the words of every file under ``specs/``."""
    files = {path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()}
    lines = [f"{name} {prompts.short_hash(files[name].read_bytes())}" for name in sorted(files)]
    return prompts.short_hash("\n".join(lines).encode("utf-8"))


def _as_text(record: dict[str, Any]) -> str:
    return json.dumps(record, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write_record(root: Path = prompts.ROOT) -> Path:
    """Write the record of the repo at ``root``; returns its file."""
    path = root / RECORD
    path.write_text(_as_text(build_record(root)), encoding="utf-8", newline="\n")
    return path


def differences(root: Path = prompts.ROOT) -> list[str]:
    """What the committed record says wrongly today, by name; an empty list when it is current."""
    path = root / RECORD
    if not path.is_file():
        return ["the whole record: it is not written yet"]
    committed = json.loads(path.read_text(encoding="utf-8"))
    built = build_record(root)
    old, new = committed.get("agents", {}), built["agents"]
    changed = [f"agent {name}" for name in sorted(old | new) if old.get(name) != new.get(name)]
    if committed.get("specs") != built["specs"]:
        changed.append("specs")
    return changed


def main(argv: list[str] | None = None, root: Path = prompts.ROOT) -> None:
    """Write the record, or with ``--check`` stop with an error when the committed one is out of date."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare only; write nothing")
    arguments = parser.parse_args(argv)
    try:
        changed = differences(root) if arguments.check else []
        if not arguments.check:
            write_record(root)
    except ValueError as error:
        raise SystemExit(f"the release record cannot be built: {error}") from error
    if changed:
        raise SystemExit(f"{RECORD.as_posix()} is out of date ({', '.join(changed)}). "
                         "Run python -m agentic_reporting.core.release_record and commit it.")


if __name__ == "__main__":
    main()
