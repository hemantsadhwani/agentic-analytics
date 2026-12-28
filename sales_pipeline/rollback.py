"""What a version was made from, and how to take the cause of a bad one out.

Going back to an earlier version must last. Moving the pointer alone would not: the next file makes a
new version, and the bad data would be in it again. So the cause goes first, then the pointer moves
(``publish.roll_back``):

    the files the live version had and the earlier one had not are withdrawn;
    decisions made since are set as they were for the earlier version;
    if the rules (code, contract, formulas) are different too, this release's rules are withdrawn:
    every run ends as ``held``, and a person is called, until a release changes the rules.

A run that is between its plan and its publish looks at the decisions again before it switches.
"""

from __future__ import annotations

from typing import Any

from sales_pipeline.contract import Contract, load_contract
from sales_pipeline.decisions import VERSIONS, decisions, write_decision
from sales_pipeline.raw import RawFile, files_in_use, raw_files
from sales_pipeline.storage import Store, get_json, json_line


class CannotRollBack(ValueError):
    """The version was never live, or nobody can say what it was made from."""


def save_version(store: Store, version: str, files: list[str], accepted: list[str], rules: str) -> None:
    """What a version is made from. The name comes from these three, so the record never changes."""
    store.write_new(f"{VERSIONS}{version}.json",
                    json_line({"version": version, "files": files, "accepted": accepted, "rules": rules}))


def _made_from(store: Store, version: str) -> dict[str, Any]:
    record = get_json(store, f"{VERSIONS}{version}.json")
    if record is None:
        raise CannotRollBack(f"no record says which files made {version}, so nothing was changed")
    return record


def _to_withdraw(contract: Contract, known: list[RawFile], wanted: set[str], withdrawn: set[str]) -> set[str]:
    """The files to leave out so that exactly ``wanted`` is used. Behind a newest full table there
    can be another one that is wrong too, so look again until none is left."""
    out: set[str] = set()
    while extra := {f.id for f in files_in_use(contract, known, withdrawn | out)} - wanted:
        out |= extra
    return out


def take_out_the_cause(store: Store, bad: str, good: str) -> None:
    """Change the decisions so that the next runs build ``good`` again, plus what arrives after ``bad``."""
    contract, before, after = load_contract(), _made_from(store, good), _made_from(store, bad)
    made, why = decisions(store), f"roll back from {bad} to {good}"
    files, wanted = raw_files(store), set(before["files"])
    last = max(f.arrival for f in files if f.id in after["files"])
    known = [f for f in files if f.arrival <= last]         # a file no version had yet is not the cause
    withdrawn = {t for t, decision in made.items() if decision == "withdrawn"}
    changes = {f: "withdrawn" for f in _to_withdraw(contract, known, wanted, withdrawn - wanted)}
    changes |= {f: "undecided" for f in wanted & withdrawn}
    changes |= {f: "accepted" for f in before["accepted"] if made.get(f) != "accepted"}
    changes |= {f: "undecided" for f in wanted - set(before["accepted"]) if made.get(f) == "accepted"}
    if before["rules"] != after["rules"]:
        changes[after["rules"]] = "withdrawn"
    for target, decision in sorted(changes.items()):
        write_decision(store, target, decision, why)
