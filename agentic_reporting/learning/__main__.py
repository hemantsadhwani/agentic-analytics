"""The learned names by hand: look, say yes or no, run the job, go back.

    python -m agentic_reporting.learning show
    python -m agentic_reporting.learning waiting                        # the words that wait for you
    python -m agentic_reporting.learning no ID --by "Asha" --why "another kind of bike"
    python -m agentic_reporting.learning yes ID --by "Asha" --why "the usual word in our shops"
    python -m agentic_reporting.learning rollback --to 3 --why "sell-in was wrong in France"
    python -m agentic_reporting.learning take-back "sell-in" --country France --why "..."
    python -m agentic_reporting.learning refuse "nopat" --why "..."          # the owner's no, kept for good
    python -m agentic_reporting.learning allow "nopat"                       # look at the word again
    python -m agentic_reporting.learning run --name try-1          # the five steps; calls paid models

``LEARNING_STORE`` says whose names: ``s3://<artifacts bucket>/learning`` for a deployed product, a local
folder without it. Going back is one small write; every running copy follows within a minute. A command
about a word holds for all its spellings with the same letters: "no-pat", "nopat", "No Pat".
A yes is only for the one word under its id, as it is shown there.

**Whoever runs this is trusted with the name after ``--by``.** There is no sign-in here: on AWS the account's
own rights decide who can write the files.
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
    """The live version with who said yes, the words held back, and every move of the pointer."""
    pointer, live = library.pointer(), library.live()
    print(f"live: version {live.version} of {library.numbers()[-1]}")
    for name in live.names:
        print(_line(name))
    for yes in library.yeses().found:
        where = "every country" if yes.everywhere else yes.country or "questions without a country"
        print(f"  yes: {yes.typed} = {yes.target} ({where}) by {yes.by}, {yes.day}: {yes.why}")
    print(f"  {len(library.waiting())} words wait for a person")
    for held in library.held():
        how = "out" if held.percent is None else f"stays at {held.percent}%"
        print(f"  held, {how}: {held.word} ({held.country or 'every country'}): {held.why}")
    for refused in library.refused():
        print(f"  refused: {refused.word} ({refused.country or 'every country'}): {refused.why}")
    for move in pointer.moves:
        print(f"  {move.day}: {move.was} -> {move.to} by {move.by}: {move.why}")


def show_waiting(library: Library) -> None:
    """One paper for each word that waits for a person."""
    from agentic_reporting.learning.asking import as_text
    waiting = library.waiting()
    for word in waiting:
        print(as_text(word))
    print(f"{len(waiting)} words wait for a person. Nobody gets one of them before a yes.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agentic_reporting.learning")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="the live names, the held words and the history")
    commands.add_parser("waiting", help="the words that wait for a person, with what to look at")
    for answer, told in (("yes", "this one word may start its trial"), ("no", "this word stays out")):
        said = commands.add_parser(answer, help=told)
        said.add_argument("id", help="as `waiting` shows it")
        said.add_argument("--by", required=True, help="your name: it is kept with the answer")
        said.add_argument("--why", required=True, help="kept with the answer")
    back = commands.add_parser("rollback", help="make an earlier version live again")
    back.add_argument("--to", type=int, required=True, help="the version number; 0: nothing learned")
    take = commands.add_parser("take-back", help="take one word out in one country")
    take.add_argument("word")
    take.add_argument("--country", help="leave out for a word that holds in every country")
    no = commands.add_parser("refuse", help="say no to a word, live or not, for good")
    no.add_argument("word")
    no.add_argument("--country", help="leave out for every country")
    again = commands.add_parser("allow", help="end a no or a hold: the loop may look at the word again")
    again.add_argument("word")
    again.add_argument("--country", help="leave out for every country")
    for command in (back, take, no):
        command.add_argument("--why", required=True, help="kept in the history")
    for command in (back, take):
        command.add_argument("--by", default="owner")
    run = commands.add_parser("run", help="the five steps of the job, here; calls paid models")
    run.add_argument("--name", required=True, help="the run's name; the same name never releases twice")
    return parser


def _change(library: Library, args: argparse.Namespace) -> None:
    """The command that a person gave, on the library."""
    from agentic_reporting.learning.words import word_key
    today = day_of(time.time())
    if args.command == "yes":
        library.say_yes(args.id, by=args.by, day=today, why=args.why)
        print("Kept. Nobody gets the word yet: the next run tests it again and starts its trial.")
    elif args.command == "no":
        library.say_no(args.id, by=args.by, day=today, why=args.why)
    elif args.command == "rollback":
        library.roll_back(args.to, by=args.by, day=today, why=args.why)
    elif args.command == "take-back":
        library.take_back(word_key(args.word), args.country, by=args.by, day=today, why=args.why)
    elif args.command == "refuse":
        library.refuse(args.word, args.country, day=today, why=args.why)
    elif args.command == "allow":
        library.allow(args.word, args.country)


def main(argv: list[str] | None = None) -> int:
    from agentic_reporting.learning.learner import library_from_env
    args = _parser().parse_args(argv)
    library = library_from_env(for_a_person=True)
    if args.command == "waiting":
        show_waiting(library)
        return 0
    if args.command == "run":
        from agentic_reporting.learning.handler import job_from_env
        from agentic_reporting.learning.steps import run_all
        print(run_all(job_from_env(), args.name))
        return 0
    try:
        _change(library, args)
    except (Superseded, ValueError) as error:
        print(f"nothing changed: {error}", file=sys.stderr)
        return 1
    print(f"store: {os.environ.get('LEARNING_STORE') or 'the local folder'}")
    show(library)
    return 0


if __name__ == "__main__":
    sys.exit(main())
