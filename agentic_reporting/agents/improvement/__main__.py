"""The improvement team's side in GitHub Actions (``.github/workflows/improve.yml``).

    python -m agentic_reporting.agents.improvement repair --diagnoses <folder> --text pull_request.md
    python -m agentic_reporting.agents.improvement check-files < changed_files.txt

``repair`` reads diagnoses only: it has no way to read a feedback file or a trace. It changes prompt files,
spec files, known cases and the result file, and it commits nothing. ``check-files`` is the last look, in the
job that may write to the repository: it stops when any other file changed.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from agentic_reporting.agents.improvement import note
from agentic_reporting.agents.improvement.ask import DEEPSEEK, GEMMA
from agentic_reporting.agents.improvement.cases import KNOWN
from agentic_reporting.agents.improvement.files import is_allowed
from agentic_reporting.agents.improvement.records import Diagnosis
from agentic_reporting.agents.improvement.repair import Workshop, repair
from agentic_reporting.core import prompts, release_record

NEW_TEST = re.compile(rf"{KNOWN}/[a-z][a-z0-9_]*/found-d-[0-9a-f]{{12}}\.yaml")
MOST_REPAIRS = 5
MADE_BY_CODE = (note.RESULTS, release_record.RECORD.as_posix())      # not by a model
DB = prompts.ROOT / "samples" / "adventureworks.sqlite"


def read_diagnoses(folder: Path) -> list[Diagnosis]:
    """Every diagnosis in ``folder``, checked again as it is read; the most failures first."""
    found = [Diagnosis.model_validate_json(path.read_text(encoding="utf-8"))
             for path in sorted(folder.glob("*.json"))]
    return sorted(found, key=lambda one: -one.group.count)[:MOST_REPAIRS]


def refused_files(paths: list[str]) -> list[str]:
    """The changed files that a pull request of this team may not hold."""
    return [path for path in paths if path not in MADE_BY_CODE and not NEW_TEST.fullmatch(path)
            and not is_allowed(path)]


def _repair(folder: Path, text: Path) -> None:
    from agentic_reporting.core.providers import get_provider
    models = {name: get_provider("bedrock-converse", name) for name in (GEMMA, DEEPSEEK)}
    shop = Workshop(prompts.ROOT, DB, models)
    notes = [repair(diagnosis, shop) for diagnosis in read_diagnoses(folder)]
    note.add_notes(notes)
    text.write_text(note.pull_request_text(notes), encoding="utf-8")
    print(f"proposed: {sum(one.outcome == 'proposed' for one in notes)}")
    print(f"dropped: {sum(one.outcome == 'dropped' for one in notes)}")


def main(argv: list[str] | None = None) -> int:
    """Run one of the two commands; 1 when a file changed that this team may not change."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    work = commands.add_parser("repair", help="turn diagnoses into tests and fixes")
    work.add_argument("--diagnoses", type=Path, required=True, help="a folder of Diagnosis files")
    work.add_argument("--text", type=Path, required=True, help="where to write the pull request's text")
    commands.add_parser("check-files", help="read changed paths from standard input")
    arguments = parser.parse_args(argv)
    if arguments.command == "repair":
        _repair(arguments.diagnoses, arguments.text)
        return 0
    bad = refused_files(sys.stdin.read().split("\n")[:-1])
    print("\n".join(f"not allowed: {path}" for path in bad) or "only allowed files changed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
