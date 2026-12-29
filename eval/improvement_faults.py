"""The planted faults of the improvement proof: read the list, check its hash, plant one in a copy.

    faults = load_faults()                      # refused when the list is not the one that was committed
    with scratch_copy() as root:
        plant(faults[0], root)
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.agents.improvement.cases import KNOWN, Case
from agentic_reporting.agents.improvement.fix import apply_edits
from agentic_reporting.agents.improvement.gate import HIDDEN
from agentic_reporting.agents.improvement.records import Edit, FaultClass
from agentic_reporting.core.feedback_record import Signal
from agentic_reporting.core.prompts import ROOT

FOLDER = ROOT / "eval" / "datasets" / "improvement"
FAULTS = FOLDER / "faults.yaml"
HASH = FOLDER / "faults.sha256"
COPIED = ("agentic_reporting/agents", "demand_agent", "skills", "specs", KNOWN, HIDDEN)


class Fault(BaseModel):
    """One planted fault: a small change in one file, and the cases that it should break."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: FaultClass
    agent: str
    file: str
    find: str
    put: str
    signal: Signal
    reason: str | None = None
    prompt: str | None = None
    bad_reply: str | None = None
    symptoms: tuple[Case, ...] = Field(min_length=1)


def list_hash() -> str:
    """One hash over the fault list, the known cases and the hidden cases."""
    files = [FAULTS, *sorted((ROOT / KNOWN).rglob("cases.yaml")), *sorted((ROOT / HIDDEN).rglob("*.yaml"))]
    parts = [f"{path.relative_to(FOLDER).as_posix()} {_text_hash(path)}" for path in files]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _text_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_faults() -> list[Fault]:
    """The committed list; it stops when the list or a case set changed after its hash was written."""
    if list_hash() != HASH.read_text(encoding="utf-8").split()[0]:
        raise SystemExit(f"{HASH.name} does not fit: the list or a case set changed after it was hashed")
    return [Fault.model_validate(one) for one in yaml.safe_load(FAULTS.read_text(encoding="utf-8"))["faults"]]


@contextlib.contextmanager
def scratch_copy() -> Iterator[Path]:
    """A folder with the prompts, the specs and the case sets of this repo, and none of its code."""
    with tempfile.TemporaryDirectory(prefix="improvement-") as folder:
        root = Path(folder).resolve()
        for part in COPIED:
            shutil.copytree(ROOT / part, root / part, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
        yield root


def plant(fault: Fault, root: Path) -> None:
    """Put the fault into the copy at ``root``; ``ValueError`` when its text is not there exactly once."""
    path = root / fault.file
    text = apply_edits(path.read_text(encoding="utf-8"), [Edit(find=fault.find, replace=fault.put)])
    path.write_text(text, encoding="utf-8", newline="\n")
