"""CLI: draft a report from a spec, pause at the human gate, publish on approval.

    python -m agentic_reporting.agents.report.run --spec specs/sales_mbr.yaml --db samples/sales.sqlite
    # a report skill (ADR-0017)
    python -m agentic_reporting.agents.report.run --skill monthly-business-review
    python -m agentic_reporting.agents.report.run --resume --thread <t> --decision approve --role approver
    # write each draft
    python -m agentic_reporting.agents.report.run --resume --thread <t> --drafts-out drafts/
    python -m agentic_reporting.agents.report.run --resume --thread <t> --decision approve --role approver
        --edit headline drafts/headline.txt too_long             # ...with an edit (ADR-0027)
    python -m agentic_reporting.agents.report.run --resume --thread <t>          # continue a crashed run
    python -m agentic_reporting.agents.report.run --list                         # audit log + paused threads
    python -m agentic_reporting.agents.report.run --spec ... --db ... --no-gate  # CI: auto-publish

A fresh run executes until the human gate and stops with the exact resume command. The
pause lives in the checkpoint (``--checkpoint-db``), so the approval can come from another
shell, another pod, or tomorrow. ``--db`` is the *data source* (opened read-only).

Who: ``--user`` / ``--role`` name the person (``identity.local_user``: claimed, not
verified). The user starts the run (``started_by``) and makes the decision; only a user with
the ``approver`` role may decide, through ``approval.decide`` (ADR-0024).

Where, locally, by default everything sits in the checkpoint file's folder
(``.agentic_reporting/``): ``checkpoints.sqlite`` (run state), ``state.sqlite`` (the audit
log; ``$STATE_STORE`` overrides), and ``blobs/`` with ``reports/<name>/<thread>.md|.html``
and ``previews/<thread>.html`` (``--out <folder>`` or ``$BLOB_STORE`` overrides).
``--forecast-store`` is the forecast store a section with a forecast ``source`` reads
(default: ``$FORECAST_STORE``, else ``forecasting/out/forecast_store.sqlite``); without one,
that section is not drafted.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from agentic_reporting.agents.report.approval import (
    APPROVER,
    REASON_CODES,
    GateAnswer,
    NotAllowed,
    NotPaused,
    decide,
    four_eyes_on,
    is_paused,
)
from agentic_reporting.agents.report.checkpoint import DEFAULT_CHECKPOINT_DB, checkpointer_for, sqlite_path
from agentic_reporting.agents.report.graph import (
    ReportRequest,
    build_graph,
    check_thread,
    citation_problems_by_section,
    config,
    initial_state,
    skill_problems_by_section,
    unsupported_by_section,
    warnings_by_section,
    write_preview,
)
from agentic_reporting.agents.report.render import render, rules_not_met_text
from agentic_reporting.core import audit, tracing
from agentic_reporting.core.budget import footer as budget_footer
from agentic_reporting.core.identity import User, local_user
from agentic_reporting.core.providers.router import PROVIDERS, resolve_name
from agentic_reporting.core.store import open_store

PREVIEW_CHARS = 110
REFUSED = 3          # exit code when the user may not make the decision


def _db_path(arg: str | None) -> str:
    return arg or os.environ.get("REPORT_CHECKPOINT_DB") or str(DEFAULT_CHECKPOINT_DB)


def _local_folder(db: str) -> Path:
    """The folder that holds all local state: the checkpoint file's folder (``.agentic_reporting``
    by default; the same default when the checkpoint is in DynamoDB)."""
    path = sqlite_path(db)
    return (path or DEFAULT_CHECKPOINT_DB).parent


def _state_store_url(db: str) -> str:
    """``$STATE_STORE``, else ``state.sqlite`` beside the checkpoint file."""
    return os.environ.get("STATE_STORE") or f"sqlite:///{(_local_folder(db) / 'state.sqlite').as_posix()}"


def _blob_location(db: str, out: str | None) -> tuple[str, str | None]:
    """``(out_dir, blob_store URL)``: ``--out`` wins, then ``$BLOB_STORE``, then
    ``blobs/`` beside the checkpoint file."""
    if out:
        return out, None
    url = os.environ.get("BLOB_STORE")
    return str(_local_folder(db) / "blobs"), url or None


def _user(args) -> User | None:
    """The person at the keyboard (claimed, not verified). None, with a message, if invalid."""
    try:
        return local_user(args.user, args.role)
    except ValueError as e:
        print(f"bad --user/--role: {e}", file=sys.stderr)
        return None


def _pending(snap) -> tuple[str, ...]:
    """Nodes a checkpointed thread still has to run (including tasks whose writes were
    saved but whose step checkpoint was not, i.e. a process killed between the two)."""
    return tuple(snap.next) or tuple(t.name for t in snap.tasks)


_paused = is_paused


def _stream(graph, payload, cfg) -> None:
    """Run to the next stop. ``durability="sync"`` persists each step's checkpoint before
    the next step starts, so a crash loses at most the section in flight."""
    step = "start" if isinstance(payload, dict) else "continue"
    _traced(graph, cfg, step, lambda: _stream_updates(graph, payload, cfg))


def _traced(graph, cfg, step: str, run) -> None:
    """Run one process step. With tracing on the step is one trace; every step of a
    thread shares one session (the thread id), so the run to the gate and the approval read
    as one story."""
    thread = cfg["configurable"]["thread_id"]
    try:
        with tracing.trace("report-writer", session_id=thread, tags=["report", step],
                           metadata={"thread": thread, "step": step}) as root:
            run()
            if tracing.enabled():
                _trace_outcome(root, graph, cfg)
    finally:
        tracing.flush()


def _trace_outcome(root: Any, graph, cfg) -> None:
    """Where the step ended, and the checker's counts as trace scores (dashboards chart them)."""
    snap = graph.get_state(cfg)
    state = snap.values
    outcome = ("paused" if _paused(snap) else
               "published" if state.get("published_path") else
               "rejected" if state.get("approval") == "rejected" else "stopped")
    _, checked, unverified = _summary(state)
    budget = state.get("budget", {})
    root.update(input={"spec": state.get("spec_name"), "thread": state.get("thread")},
                output={"outcome": outcome, "published_path": state.get("published_path"),
                        "decided_by": state.get("decided_by")},
                metadata={"spec_version": state.get("spec_version"),
                          "model": state.get("model_label"),
                          "llm_calls": budget.get("llm_calls"),
                          "spent_usd": budget.get("spent_usd")})
    root.score_trace(name="numbers_checked", value=checked)
    root.score_trace(name="unverified_numbers", value=unverified)
    root.score_trace(name="outcome", value=outcome)


def _stream_updates(graph, payload, cfg) -> None:
    for chunk in graph.stream(payload, cfg, stream_mode="updates", durability="sync"):
        for node, update in chunk.items():
            if not isinstance(update, dict):
                continue
            if node == "fetch":
                _print_fetch(update)
            elif node == "draft":
                state = graph.get_state(cfg).values
                total = len(state["spec"]["sections"])
                i = update.get("cursor", 0)
                sid = state["spec"]["sections"][i - 1]["id"]
                why = (update.get("draft_failures") or {}).get(sid)
                print(f"  · draft {i}/{total} {sid}" + (f" FAILED ({why})" if why else ""))
            elif node == "check":
                bad = {s: c["unsupported"] for s, c in update["checks"].items()
                       if c["unsupported"]}
                n = sum(c["numbers_checked"] for c in update["checks"].values())
                print(f"  · check: {n} numbers, "
                      + (f"unsupported {bad}" if bad else "all traced to a query"))
            elif node == "repair":
                print(f"  · repair: re-drafted {', '.join(update.get('repaired', [])) or '-'}")


def _print_fetch(update: dict[str, Any]) -> None:
    """One line per forecast section: how many rows came back, or why none did."""
    failures = update.get("fetch_failures") or {}
    for sid, why in failures.items():
        print(f"  · fetch {sid}: forecast unavailable ({why})")
    for sid in update.get("forecast_meta") or {}:
        if sid not in failures:
            print(f"  · fetch {sid}: {len(update['queries'][sid]['rows'])} forecast rows")


def _summary(state: dict[str, Any]) -> tuple[int, int, int]:
    if state.get("report_md"):
        unverified, checked = state.get("unverified", []), state.get("numbers_checked", 0)
    else:
        _, unverified, checked = render(state)
    return len(state.get("spec", {}).get("sections", [])), checked, len(unverified)


def _print_report_line(state: dict[str, Any]) -> None:
    n, m, k = _summary(state)
    rules = f", {rules_not_met_text(state)}" if state.get("skill") else ""
    print(f"report: {n} sections, {m} numbers checked, {k} unverified{rules}")


def _preview(state: dict[str, Any]) -> None:
    drafts, failures = state.get("drafts", {}), state.get("draft_failures", {})
    for sec in state["spec"]["sections"]:
        d = drafts.get(sec["id"])
        text = d["text"] if d else f"(not drafted: {failures.get(sec['id'], '?')})"
        if len(text) > PREVIEW_CHARS:
            text = text[:PREVIEW_CHARS - 1] + "…"
        print(f"  | {sec['heading']}: {text}")


def _outcome(graph, cfg, thread: str, db: str) -> int:
    snap = graph.get_state(cfg)
    state = snap.values
    if _paused(snap):
        print(f"PAUSED thread={thread} (publish?) started by {state.get('started_by') or '?'}")
        _preview(state)
        try:    # the approver reads the same page; under previews/, never under reports/
            print(f"  preview: {write_preview(state)}")
        except Exception as e:   # noqa: BLE001 - a preview is a convenience; the pause stands
            print(f"  preview not written: {type(e).__name__}: {e}")
        unsupported = unsupported_by_section(state)
        print(f"  unsupported: {unsupported or 'none'}"
              + ("  (will publish as [unverified] if approved)" if unsupported else ""))
        cites = citation_problems_by_section(state)
        if cites:
            print(f"  citation problems after repair: {cites}")
        _print_skill_problems(state)
        for sid, ws in warnings_by_section(state).items():
            for w in ws:
                print(f"  check meaning [{sid}]: {w}")
        if state.get("draft_failures"):
            print(f"  not drafted: {state['draft_failures']}")
        db_flag = "" if db == str(DEFAULT_CHECKPOINT_DB) else f" --checkpoint-db {db}"
        print(f"  approve: python -m agentic_reporting.agents.report.run --resume --thread {thread} "
              f"--decision approve --role {APPROVER}{db_flag}   (or --decision reject)")
        if four_eyes_on():
            print(f"  four-eyes rule is on: {state.get('started_by')} started this run, so "
                  "another approver must approve it (add --user <their id>)")
    elif state.get("published_path"):
        print(f"PUBLISHED {state['published_path']}")
        _print_skill_problems(state)        # --no-gate publishes them; say so
    elif state.get("approval") == "rejected":
        print(f"REJECTED thread={thread}")
    else:
        print(f"STOPPED thread={thread} (next: {', '.join(_pending(snap)) or '-'})")
    _print_report_line(state)
    stop = state.get("stop_reason") or ("paused" if _paused(snap) else None)
    print(budget_footer(state.get("budget", {}), stop))
    return 0


def _print_skill_problems(state: dict[str, Any]) -> None:
    """A skill's own rules (checks.yaml) that a section still breaks after the repair."""
    for sid, problems in skill_problems_by_section(state).items():
        print(f"  skill checks failed [{sid}]: {'; '.join(problems)}")


def _crashed(thread: str, db: str, err: Exception) -> int:
    db_flag = "" if db == str(DEFAULT_CHECKPOINT_DB) else f" --checkpoint-db {db}"
    print(f"CRASHED thread={thread}: {type(err).__name__}: {str(err)[:200]}", file=sys.stderr)
    print(f"  continue from the last checkpoint: python -m agentic_reporting.agents.report.run --resume "
          f"--thread {thread}{db_flag}", file=sys.stderr)
    return 1


def _list(graph, saver, db: str) -> int:
    url = _state_store_url(db)
    store = open_store(url)
    rows = audit.recent(store)
    print(f"audit ({url}, newest first, at most 20):")
    if not rows:
        print("  (no decisions yet)")
    for r in rows:
        print(f"  {r['created_at']}  {r['thread']:<34} {r['decision']:<16} "
              f"started by {r.get('started_by') or '?':<12} decided by {r['decided_by']:<12} "
              f"spec {r['spec']}@{r['spec_version'][:8]}  {r['provider']}/{r['model']}  "
              f"${r['usd']:.4f} {r['llm_calls']} calls  {r['sections']} sections  "
              f"{r['numbers_checked']} checked  {r['unverified']} unverified")
    open_threads: list[str] = []
    try:
        for tup in saver.list(None):
            t = tup.config["configurable"]["thread_id"]
            if t not in open_threads and audit.find(store, t) is None:
                open_threads.append(t)
    except ValueError:      # the DynamoDB saver lists one thread at a time, never all of them
        print("open threads: this checkpointer cannot list all threads")
        return 0
    waiting = []
    for t in open_threads:
        snap = graph.get_state(config(t))
        if _paused(snap):
            waiting.append(f"  {t}  PAUSED at gate")
        elif _pending(snap):
            waiting.append(f"  {t}  unfinished (next: {', '.join(_pending(snap))}) "
                           "-> --resume to continue")
    if waiting:
        print("open threads:")
        print("\n".join(waiting))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m agentic_reporting.agents.report.run",
        description="Draft a report from read-only SQL facts, check every number, "
                    "pause for a human, publish, audit.")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--spec", help="report spec YAML (e.g. specs/sales_mbr.yaml)")
    what.add_argument("--skill", metavar="NAME",
                      help="report skill: a folder under skills/ (e.g. monthly-business-review; "
                           "python -m agentic_reporting.agents.report.skills list)")
    ap.add_argument("--db", help="data source: SQLite file, opened read-only "
                                 "(default: the spec's `db:`)")
    ap.add_argument("--forecast-store", metavar="PATH",
                    help="forecast store for sections with a forecast source (default: "
                         "$FORECAST_STORE, else forecasting/out/forecast_store.sqlite)")
    ap.add_argument("--out", metavar="FOLDER",
                    help="local folder for published reports and previews: "
                         "<out>/reports/<name>/<thread>.md|.html, <out>/previews/<thread>.html "
                         "(default: $BLOB_STORE, file:// or s3://, else blobs/ beside the "
                         "checkpoint file). Read when a run starts; kept in the run's state")
    ap.add_argument("--checkpoint-db", metavar="PATH",
                    help="run state: a SQLite path or dynamodb://<table> (default: "
                         f"$REPORT_CHECKPOINT_DB or {DEFAULT_CHECKPOINT_DB}). The audit log is in "
                         "state.sqlite in the same folder, or $STATE_STORE")
    ap.add_argument("--thread", help="thread id, [A-Za-z0-9._-] (default: <spec>-<UTC timestamp>); "
                                     "required with --resume")
    ap.add_argument("--resume", action="store_true",
                    help="with --decision: answer a thread paused at the gate; without: "
                         "continue a crashed or interrupted thread from its last checkpoint")
    ap.add_argument("--decision", choices=["approve", "reject"],
                    help="with --resume; needs a user with the approver role (--role approver). "
                         "With $REPORT_FOUR_EYES=1 the user who started the run may not approve it")
    ap.add_argument("--note", default="", help="with --decision: a short note kept in the audit row")
    ap.add_argument("--edit", nargs=3, action="append", metavar=("SECTION", "FILE", "REASON"),
                    help="with --decision approve: publish FILE's text for SECTION instead of the "
                         "draft; REASON is one of " + ", ".join(REASON_CODES) + ". The text is "
                         "checked like a draft. Repeat for more sections (ADR-0027)")
    ap.add_argument("--drafts-out", metavar="FOLDER",
                    help="with --resume on a paused thread: write each section's draft to "
                         "FOLDER/<section>.txt (to edit), and change nothing")
    ap.add_argument("--user", metavar="ID",
                    help="who you are: starts a new run (started_by) or makes the decision "
                         "(default: $REPORT_USER, else your login name). Claimed, not verified")
    ap.add_argument("--role", metavar="ROLES",
                    help="your roles, comma separated; 'approver' may decide at the gate "
                         "(default: $REPORT_ROLES, else none). Claimed, not verified")
    ap.add_argument("--list", action="store_true",
                    help="print recent audit rows and threads still open")
    ap.add_argument("--no-gate", action="store_true",
                    help="skip the human gate and AUTO-PUBLISH: numbers the checker cannot "
                         "trace to a query are replaced with [unverified]. For CI and evals; "
                         "the audit row says decision='auto (--no-gate)'")
    ap.add_argument("--provider", choices=list(PROVIDERS),
                    help="LLM provider (default: $LLM_PROVIDER, else the offline fake)")
    ap.add_argument("--max-usd", type=float, default=None,
                    help="stop drafting once estimated spend reaches this (default: unbounded)")
    ap.add_argument("--max-llm-calls", type=int, default=None,
                    help="stop drafting after this many LLM calls (default: unbounded)")
    return ap


def _check_new_run(ap: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Exit with a usage error unless the arguments describe a new run (a spec or a known skill)."""
    if args.decision or args.edit or args.drafts_out:
        ap.error("--decision, --edit and --drafts-out only make sense with --resume --thread <id>")
    if not (args.spec or args.skill):
        ap.error("--spec or --skill is required for a new run")
    if args.skill:
        from agentic_reporting.agents.report.skills import SkillError, skill_dir
        try:
            skill_dir(args.skill)
        except SkillError as e:
            ap.error(f"{e} (python -m agentic_reporting.agents.report.skills list)")


def _new_thread_id(ap: argparse.ArgumentParser, args: argparse.Namespace) -> str:
    """``--thread``, else ``<spec or skill name>-<UTC time>``; a usage error if it is not a safe id."""
    stem = Path(args.skill).name if args.skill else Path(args.spec).stem
    thread = args.thread or f"{stem}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    try:
        check_thread(thread)
    except ValueError as e:
        ap.error(str(e))
    return thread


def main(argv: list[str] | None = None, provider: Any = None) -> int:
    """CLI entry point. ``provider`` injects a provider object (tests only)."""
    ap = build_parser()
    args = ap.parse_args(argv)
    db = _db_path(args.checkpoint_db)
    saver = checkpointer_for(db)
    graph = build_graph(saver, provider=provider)

    if args.list:
        return _list(graph, saver, db)

    if args.resume:
        if not args.thread:
            ap.error("--resume needs --thread <id> (see --list)")
        return _resume(graph, args, db)
    _check_new_run(ap, args)

    user = _user(args)
    if user is None:
        return 2
    name = getattr(provider, "name", "injected") if provider is not None else resolve_name(args.provider)
    thread = _new_thread_id(ap, args)
    cfg = config(thread)
    if graph.get_state(cfg).values:
        print(f"thread {thread!r} already exists in {db}; pass a new --thread or --resume it",
              file=sys.stderr)
        return 2
    what = f"skill={args.skill}" if args.skill else f"spec={args.spec}"
    print(f"run thread={thread} {what} provider={name} started by {user.user_id}"
          + (" (no gate: auto-publish)" if args.no_gate else ""))
    out_dir, blob_url = _blob_location(db, args.out)
    try:
        _stream(graph, initial_state(ReportRequest(
            args.spec or "", db_path=args.db, out_dir=out_dir, blob_store=blob_url,
            provider=name, no_gate=args.no_gate, max_usd=args.max_usd,
            max_llm_calls=args.max_llm_calls, thread=thread, state_store=_state_store_url(db),
            forecast_store=args.forecast_store, skill=args.skill, started_by=user.user_id)), cfg)
    except Exception as e:   # noqa: BLE001 - report the crash and how to resume, exit 1
        return _crashed(thread, db, e)
    return _outcome(graph, cfg, thread, db)


def _resume(graph, args, db: str) -> int:
    thread = args.thread
    cfg = config(thread)
    snap = graph.get_state(cfg)
    if not snap.values:
        print(f"no thread {thread!r} in {db}", file=sys.stderr)
        return 2
    if args.drafts_out:
        if not _paused(snap):
            print(f"thread {thread!r} is not paused at the gate", file=sys.stderr)
            return 2
        return _write_drafts(snap.values, Path(args.drafts_out))
    if args.decision:
        if not _paused(snap):
            hint = " (it is mid-run: drop --decision to continue it)" if _pending(snap) else ""
            print(f"thread {thread!r} is not paused at the gate{hint}", file=sys.stderr)
            return 2
        return _decide(graph, args, db)
    else:
        if _paused(snap):
            print(f"thread {thread!r} is paused at the gate: pass --decision approve|reject",
                  file=sys.stderr)
            return 2
        pending = _pending(snap)
        if not pending:
            print(f"thread {thread!r} already finished "
                  f"({snap.values.get('approval') or snap.values.get('stop_reason') or 'done'})",
                  file=sys.stderr)
            return 2
        print(f"  · continuing thread {thread} from checkpoint (next: {', '.join(pending)})")
    try:
        _stream(graph, None, cfg)
    except Exception as e:   # noqa: BLE001
        return _crashed(thread, db, e)
    return _outcome(graph, cfg, thread, db)


def _decide(graph, args, db: str) -> int:
    """Answer the gate through ``approval.decide``, the one door (the web API uses it too)."""
    thread, cfg = args.thread, config(args.thread)
    user = _user(args)
    if user is None:
        return 2
    try:
        edits = _read_edits(args.edit)
        _traced(graph, cfg, "decision",
                lambda: decide(graph, thread, user, GateAnswer(args.decision, args.note, edits=edits)))
    except (NotAllowed, NotPaused, ValueError) as e:
        print(f"REFUSED thread={thread}: {e}. Nothing was published or recorded.", file=sys.stderr)
        return REFUSED
    except Exception as e:   # noqa: BLE001
        return _crashed(thread, db, e)
    return _outcome(graph, cfg, thread, db)


def _read_edits(triples: list[list[str]] | None) -> dict[str, dict[str, str]]:
    """``--edit SECTION FILE REASON`` as ``{section: {"text", "reason"}}``. ``approval.decide``
    checks them; a file that cannot be read is a ``ValueError`` here."""
    out: dict[str, dict[str, str]] = {}
    for sid, file, reason in triples or []:
        try:
            out[sid] = {"text": Path(file).read_text(encoding="utf-8"), "reason": reason}
        except OSError as e:
            raise ValueError(f"cannot read the edit for {sid!r}: {e}") from e
    return out


def _write_drafts(state: dict[str, Any], folder: Path) -> int:
    """One file per drafted section: copy one, change it, and pass it with ``--edit``."""
    folder.mkdir(parents=True, exist_ok=True)
    for sid, d in (state.get("drafts") or {}).items():
        (folder / f"{sid}.txt").write_text(d["text"] + "\n", encoding="utf-8")
        print(f"  {folder / f'{sid}.txt'}")
    print(f"reasons for an edit: {', '.join(REASON_CODES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
