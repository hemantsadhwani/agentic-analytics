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
from sales_pipeline.contract import CONTRACT_FILE, ROOT, Contract
from sales_pipeline.decisions import targets
from sales_pipeline.gold import write_gold
from sales_pipeline.live_copy import refresh as refresh_live_copy
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.rollback import save_version
from sales_pipeline.silver import SilverBuilder, newly_waiting, write_silver
from sales_pipeline.storage import Store
from sales_pipeline.warehouse_load import Warehouse, let_readers_in, load_live

State = dict[str, Any]
MAX_ATTEMPTS = 5            # times one run may start again because another run published first
MOST_LISTED = 20            # refused files named in the state; every one has its own record in ops/
# step -> {status: next step}. Any other status ends the run; see ENDS.
NEXT: dict[str, dict[str, str]] = {
    "land": {"landed": "plan"},
    "plan": {"new_version": "silver", "unchanged": "load"},
    "silver": {"cleaned": "gold"},
    "gold": {"agreed": "balance"},
    "balance": {"balanced": "publish"},
    "publish": {"published": "load", "moved": "plan"},
    "load": {"loaded": "refresh"},
    "refresh": {},
}
# How a run can end. False: a person must look, so the state machine fails and the alarm rings.
# ``needs_a_person``: the good rows may be live, but a file was refused or new rows wait in quarantine.
ENDS = {"refreshed": True, "waiting": True, "needs_a_person": False, "stopped": False, "unbalanced": False,
        "refused": False, "held": False, "superseded": False}


@dataclass(frozen=True)
class Settings:
    store: Store
    contract: Contract
    warehouse: Warehouse | None = None      # None: the app still reads its own file (ADR-0050)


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


def rules_target() -> str:
    """The name of this release's rules in a decision (``rollback.py`` withdraws it)."""
    return "rules-" + hashlib.sha256(rules_hash().encode()).hexdigest()[:16]


def _for_a_person(state: State, *problems: str) -> str:
    """What this run found that a person must look at, the given problems first; empty when nothing."""
    found = [*problems, *state.get("newly_refused", []), state.get("newly_waiting", "")]
    return "; ".join(filter(None, found))


def _files_of_run(settings: Settings, state: State) -> list[raw.RawFile]:
    """The files the run planned with. A file that landed since waits for the next run."""
    files = {f.id: f for f in raw.raw_files(settings.store)}
    return [files[file_id] for file_id in state["files"]]


def land(settings: Settings, state: State) -> State:
    """Copy new files from ``incoming/`` into raw."""
    landing = raw.land(settings.store, settings.contract, state["started_at"])
    new = [f"refused {found['key']}: {found['reason']}" for found in landing.newly_refused[:MOST_LISTED]]
    return {**state, "status": "landed", "landed": len(landing.landed), "skipped": len(landing.skipped),
            "refused_files": landing.refused[:MOST_LISTED], "newly_refused": new}


def _nothing_to_build(settings: Settings, state: State, status: str) -> State:
    """The run ends here or only repairs ``live/``. If a person must look, its record says at what."""
    message = _for_a_person(state)
    if message or state.get("attempt", 1) > 1:
        balancing.save_record(settings.store, state, status, message)
    if message and status == "waiting":
        status = "needs_a_person"
    return {**state, "status": status, "message": message[:300]}


def plan(settings: Settings, state: State) -> State:
    """Name the version these files make. Live already: nothing to build. Rules a person took back:
    nothing may be built until a release changes them."""
    store, contract = settings.store, settings.contract
    state = {**state, "attempt": state.get("attempt", 0) + 1, "newly_waiting": ""}
    if state["attempt"] > MAX_ATTEMPTS:
        balancing.save_record(store, state, "superseded", "other runs kept publishing first")
        return {**state, "status": "superseded"}
    pointer = publishing.read_pointer(store)            # before the decisions: see publish
    withdrawn = targets(store, "withdrawn")
    files = raw.files_in_use(contract, raw.raw_files(store), withdrawn)
    if missing := raw.missing_files(contract, files):
        return _nothing_to_build(settings, {**state, "missing": missing}, "waiting")
    accepted = targets(store, "accepted") & {f.id for f in files}
    version = _version(files, accepted)
    state |= {"version": version, "live_tag": pointer.tag, "files": [f.id for f in files],
              "accepted": sorted(accepted)}
    save_version(store, version, state["files"], state["accepted"], rules_target())
    if pointer.live is not None and version == pointer.live.version:
        return _nothing_to_build(settings, state, "unchanged")
    if rules_target() in withdrawn:
        message = _for_a_person(state, f"a person rolled back this release ({rules_target()}): "
                                       "publish waits for the next release")
        balancing.save_record(store, state, "held", message)
        return {**state, "status": "held", "message": message}
    return {**state, "status": "new_version"}


def silver(settings: Settings, state: State) -> State:
    """Clean the files. Too many bad rows in one file: the run stops, the live version stays."""
    store, files, accepted = settings.store, _files_of_run(settings, state), set(state["accepted"])
    built = SilverBuilder(store, settings.contract, accepted).build(files)
    write_silver(store, settings.contract, state["version"], built)
    if built.over_limit:
        counts = balancing.check_silver(store, settings.contract, state["version"], files, accepted)
        message = _for_a_person(state, *built.over_limit, *counts.problems)
        balancing.save_record(store, state, "stopped", message, counts)
        return {**state, "status": "stopped", "message": message[:300]}
    return {**state, "status": "cleaned", "quarantined": len(built.quarantine), "repeats": len(built.repeats),
            "newly_waiting": newly_waiting(built.quarantine, _live_quarantine(store))}


def _live_quarantine(store: Store) -> list[dict[str, Any]]:
    live = publishing.read_pointer(store).live
    return [] if live is None else read_rows(store, table_key("silver", live.version, "sales_quarantine"))


def gold(settings: Settings, state: State) -> State:
    """Make the agreed tables from silver."""
    write_gold(settings.store, settings.contract, state["version"])
    return {**state, "status": "agreed"}


def balance(settings: Settings, state: State) -> State:
    """Recount the stored files. Anything that does not add up ends the run here."""
    found = balancing.check(settings.store, settings.contract, state["version"],
                            _files_of_run(settings, state), set(state["accepted"]))
    status = "balanced" if found.balanced else "unbalanced"
    balancing.save_record(settings.store, state, status, "; ".join(found.problems), found)
    return {**state, "status": status, "message": "; ".join(found.problems)[:300]}


def _decided_since(settings: Settings, state: State) -> bool:
    """A person withdrew or accepted something of this version after the run was planned."""
    withdrawn, files = targets(settings.store, "withdrawn"), set(state["files"])
    accepted = targets(settings.store, "accepted") & files
    return bool(withdrawn & {*files, rules_target()}) or accepted != set(state["accepted"])


def publish(settings: Settings, state: State) -> State:
    """Compare with the live version and move the pointer, unless another run or a person came first.

    The pointer is read before the decisions, and ``roll_back`` writes them in the other order. So a
    roll back at this very moment is seen here, or the switch fails: it is never undone.
    """
    store, version = settings.store, state["version"]
    pointer = publishing.read_pointer(store)
    if pointer.live is None or pointer.live.version != version:     # else: died after the switch, or a twin
        if pointer.tag != state["live_tag"] or _decided_since(settings, state):
            return {**state, "status": "moved"}
        if problem := balancing.publish_problem(store, settings.contract, state):
            balancing.save_record(store, state, "unbalanced", problem)
            return {**state, "status": "unbalanced", "message": problem[:300]}
        rows, money = publishing.totals(store, version)
        new = publishing.Live(version, state["started_at"], state["run_id"], rows, str(money))
        change = publishing.Change(pointer.live, new, frozenset(state["files"]), rules_target())
        if problem := publishing.switch_problem(store, settings.contract, change):
            balancing.save_record(store, state, "refused", _for_a_person(state, problem))
            return {**state, "status": "refused", "message": problem[:300]}
        if not publishing.switch(store, pointer, new):
            return {**state, "status": "moved"}
    balancing.save_record(store, state, "published", _for_a_person(state))
    return {**state, "status": "published"}


def load(settings: Settings, state: State) -> State:
    """Bring the warehouse to the live version, and then the app. Nothing to do without a warehouse."""
    if settings.warehouse is not None:
        load_live(settings.store, settings.contract, settings.warehouse)
    return {**state, "status": "loaded"}


def refresh(settings: Settings, state: State) -> State:
    """Copy the live version to the folder Athena reads. With nothing new it repairs a dead run.

    This is the last step, so it also says if a person must look, although the good rows are live."""
    changed = refresh_live_copy(settings.store, settings.contract)
    message = _for_a_person(state)
    return {**state, "status": "needs_a_person" if message else "refreshed", "tables_changed": changed,
            "message": message[:300]}


def grant(settings: Settings) -> State:
    """Let the functions that a deploy added read the warehouse. The deploy sends it; no run does."""
    if settings.warehouse is None:
        raise ValueError("there is no warehouse to let a reader into")
    let_readers_in(settings.warehouse)
    return {"status": "granted"}


def fail(settings: Settings, state: State, error: str) -> State:
    """Write down that a step broke."""
    balancing.save_record(settings.store, state, "failed", error)
    return {**state, "status": "failed", "message": error[:300]}


STEPS = {"land": land, "plan": plan, "silver": silver, "gold": gold, "balance": balance,
         "publish": publish, "load": load, "refresh": refresh}
