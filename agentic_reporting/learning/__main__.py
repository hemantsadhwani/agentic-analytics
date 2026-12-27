"""The learned names by hand: look, run the job, go back.

    python -m agentic_reporting.learning show
    python -m agentic_reporting.learning rollback --to 3 --why "sell-out was wrong in France"
    python -m agentic_reporting.learning take-back "sell-out" --country France --why "..."
    python -m agentic_reporting.learning run --name try-1          # the five steps; calls paid models

``LEARNING_STORE`` says whose names: ``s3://<artifacts bucket>/learning`` for a deployed product, a local
folder without it. Going back is one small write; every running copy follows within a minute.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from agentic_reporting.learning.library import Library, Superseded
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.signals import day_of


def _line(name: LearnedName) -> str:
    seen_by = f"trial, {name.percent}% of people" if name.stage == "trial" else name.stage
    return (f"  {name.typed:<24} {name.target:<60} {name.country or 'every country':<16} "
            f"{seen_by} ({name.people} people, since {name.since})")


def show(library: Library) -> None:
    """The live version, the words held back, and every move of the pointer."""
    pointer, live = library.pointer(), library.live()
    print(f"live: version {live.version} of {library.numbers()[-1]}")
    for name in live.names:
        print(_line(name))
    for held in library.held():
        print(f"  held back: {held.word} ({held.country or 'every country'}): {held.why}")
    for move in pointer.moves:
        print(f"  {move.day}: {move.was} -> {move.to} by {move.by}: {move.why}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agentic_reporting.learning")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="the live names, the held words and the history")
    back = commands.add_parser("rollback", help="make an earlier version live again")
    back.add_argument("--to", type=int, required=True, help="the version number; 0: nothing learned")
    take = commands.add_parser("take-back", help="take one word out in one country")
    take.add_argument("word")
    take.add_argument("--country", help="leave out for a word that holds in every country")
    for command in (back, take):
        command.add_argument("--why", required=True, help="kept in the history")
        command.add_argument("--by", default="owner")
    run = commands.add_parser("run", help="the five steps of the job, here; calls paid models")
    run.add_argument("--name", required=True, help="the run's name; the same name never releases twice")
    return parser


def main(argv: list[str] | None = None) -> int:
    from agentic_reporting.learning.learner import library_from_env
    from agentic_reporting.learning.words import word_key
    args = _parser().parse_args(argv)
    library, today = library_from_env(), day_of(time.time())
    if args.command == "run":
        from agentic_reporting.learning.handler import job_from_env
        from agentic_reporting.learning.steps import run_all
        print(run_all(job_from_env(), args.name))
        return 0
    try:
        if args.command == "rollback":
            library.roll_back(args.to, by=args.by, day=today, why=args.why)
        elif args.command == "take-back":
            library.take_back(word_key(args.word), args.country, by=args.by, day=today, why=args.why)
    except (Superseded, ValueError) as error:
        print(f"nothing changed: {error}", file=sys.stderr)
        return 1
    print(f"store: {os.environ.get('LEARNING_STORE') or 'the local folder'}")
    show(library)
    return 0


if __name__ == "__main__":
    sys.exit(main())
