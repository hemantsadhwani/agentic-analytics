"""The steps of a run. Each takes the run's small state and returns it with a ``status``.

Every step can be repeated: it reads files and writes files whose names come from their content.
A run that died halfway is simply run again. ``NEXT`` says what follows what; the state machine on
AWS (``infra/modules/app/sales.tf``) has the same order, and a test compares the two.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sales_pipeline import balance as balancing
from sales_pipeline import publish as publishing
from sales_pipeline import raw
from sales_pipeline.catalogue import Catalogue
from sales_pipeline.contract import CONTRACT_FILE, ROOT, Contract
from sales_pipeline.gold import write_gold
from sales_pipeline.silver import SilverBuilder, write_silver
from sales_pipeline.storage import Store

State = dict[str, Any]
MAX_ATTEMPTS = 5            # times one run may start again because another run published first
# step -> {status: next step}. Any other status ends the run; see ENDS.
NEXT: dict[str, dict[str, str]] = {
    "land": {"landed": "plan"},
    "plan": {"new_version": "silver", "unchanged": "catalogue"},
    "silver": {"cleaned": "gold"},
    "gold": {"agreed": "balance"},
    "balance": {"balanced": "publish"},
    "publish": {"published": "catalogue", "moved": "plan"},
    "catalogue": {},
}
# How a run can end. False: a person must look, so the state machine fails and the alarm rings.
ENDS = {"catalogued": True, "waiting": True, "stopped": False, "unbalanced": False, "refused": False,
        "superseded": False}


@dataclass(frozen=True)
class Settings:
    store: Store
    contract: Contract
    catalogue: Catalogue | None = None      # None on a folder: there is no Glue there


def rules_hash() -> str:
    """A short code of everything that shapes a version: this package, the contract, the formulas."""
    code = sorted(Path(__file__).resolve().parent.glob("*.py"))
    others = [CONTRACT_FILE, ROOT / "specs" / "metrics.yaml", ROOT / "samples" / "load_adventureworks.py"]
    digest = hashlib.sha256()
    for path in [*code, *others]:
        digest.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def _version(files: list[raw.RawFile], accepted: set[str]) -> str:
    """The same files, decisions and rules always make the same name."""
    parts = [rules_hash(), *(f.id for f in files), "accepted", *sorted(accepted & {f.id for f in files})]
    return "v" + hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _targets(settings: Settings, decision: str) -> set[str]:
    return {target for target, made in raw.decisions(settings.store).items() if made == decision}


def _files_of_run(settings: Settings, state: State) -> list[raw.RawFile]:
    """The files the run planned with. A file that landed since waits for the next run."""
    files = {f.id: f for f in raw.raw_files(settings.store)}
    return [files[file_id] for file_id in state["files"]]


def land(settings: Settings, state: State) -> State:
    """Copy new files from ``incoming/`` into raw."""
    landing = raw.land(settings.store, settings.contract, state["started_at"])
    return {**state, "status": "landed", "landed": len(landing.landed), "skipped": len(landing.skipped),
            "refused_files": landing.refused[:20]}


def plan(settings: Settings, state: State) -> State:
    """Name the version these files make. Live already, or taken back by a person: nothing to build."""
    attempt = state.get("attempt", 0) + 1
    if attempt > MAX_ATTEMPTS:
        balancing.save_record(settings.store, state, "superseded", "other runs kept publishing first")
        return {**state, "status": "superseded"}
    withdrawn = _targets(settings, "withdrawn")
    files = raw.files_in_use(settings.contract, raw.raw_files(settings.store), withdrawn)
    if missing := raw.missing_files(settings.contract, files):
        return {**state, "status": "waiting", "missing": missing}
    accepted = _targets(settings, "accepted")
    version = _version(files, accepted)
    pointer = publishing.read_pointer(settings.store)
    known = pointer.live is not None and version in (pointer.live.version, *pointer.live.taken_back)
    return {**state, "status": "unchanged" if known else "new_version", "attempt": attempt,
            "version": version, "live_tag": pointer.tag, "files": [f.id for f in files],
            "accepted": sorted(accepted & {f.id for f in files})}


def silver(settings: Settings, state: State) -> State:
    """Clean the files. Too many bad rows in one file: the run stops, the live version stays."""
    store, files = settings.store, _files_of_run(settings, state)
    built = SilverBuilder(store, settings.contract, set(state["accepted"])).build(files)
    write_silver(store, settings.contract, state["version"], built)
    waiting, repeats = len(built.quarantine), len(built.repeats)
    if built.over_limit:
        counts = balancing.Balance(rows_silver=sum(len(rows) for rows in built.tables.values()),
                                   rows_quarantine=waiting, rows_repeats=repeats)
        balancing.save_record(store, state, "stopped", "; ".join(built.over_limit), counts)
        return {**state, "status": "stopped", "message": built.over_limit[0]}
    return {**state, "status": "cleaned", "quarantined": waiting, "repeats": repeats}


def gold(settings: Settings, state: State) -> State:
    """Make the agreed tables from silver."""
    write_gold(settings.store, settings.contract, state["version"])
    return {**state, "status": "agreed"}


def balance(settings: Settings, state: State) -> State:
    """Recount the stored files. Anything that does not add up ends the run here."""
    found = balancing.check(settings.store, settings.contract, state["version"],
                            _files_of_run(settings, state))
    status = "balanced" if found.balanced else "unbalanced"
    balancing.save_record(settings.store, state, status, "; ".join(found.problems), found)
    return {**state, "status": status, "message": "; ".join(found.problems)[:300]}


def publish(settings: Settings, state: State) -> State:
    """Compare with the live version and move the pointer, unless another run moved it first."""
    store, version = settings.store, state["version"]
    pointer = publishing.read_pointer(store)
    if pointer.live is None or pointer.live.version != version:     # else: died after the switch, or a twin
        if pointer.tag != state["live_tag"]:
            return {**state, "status": "moved"}
        rows, money = publishing.totals(store, version)
        problem = publishing.change_problem(pointer.live, rows, money, settings.contract.limits.total_change)
        if problem and version not in _targets(settings, "accepted"):
            balancing.save_record(store, state, "refused", problem)
            return {**state, "status": "refused", "message": problem}
        new = publishing.Live(version, state["started_at"], state["run_id"], rows, str(money))
        if not publishing.switch(store, pointer, new):
            return {**state, "status": "moved"}
    balancing.save_record(store, state, "published")
    return {**state, "status": "published"}


def catalogue(settings: Settings, state: State) -> State:
    """Let the Glue tables follow the pointer. Also runs when nothing is new, to repair a dead run."""
    moved = settings.catalogue.follow(settings.store, settings.contract) if settings.catalogue else 0
    return {**state, "status": "catalogued", "tables_moved": moved}


def fail(settings: Settings, state: State, error: str) -> State:
    """Write down that a step broke."""
    balancing.save_record(settings.store, state, "failed", error)
    return {**state, "status": "failed", "message": error[:300]}


STEPS = {"land": land, "plan": plan, "silver": silver, "gold": gold, "balance": balance,
         "publish": publish, "catalogue": catalogue}
