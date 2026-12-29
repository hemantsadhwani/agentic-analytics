"""Bronze examples: drafts that passed every check, for every month of the replay.

    python -m finetuning.section_writer.bronze --provider fake --max-usd 0 --out .finetune/bronze.jsonl
    AWS_PROFILE=agentic python -m finetuning.section_writer.bronze --provider bedrock-converse \\
        --model deepseek.v3.2 --max-usd 0.50 --out .finetune/bronze.jsonl

For each report month (Jan 2012 to Nov 2013) it makes an as-of copy of the warehouse
(``asof.py``), runs the EXISTING report flow on it with ``--no-gate`` (load, query, fetch,
draft, check, one repair), and keeps each section that passed every check: the number
checker, the citations and the skill's own rules. No person reads them; that is what bronze
means. A report runs only for a period it has not covered yet: the quarterly report's quarter
is found from the data (``asof.data_month``), so it runs 7 times, not 23.

**Cost.** ``--max-usd`` is a hard cap for the whole run and is required. Each report gets the
money that is left as its own budget, so the graph stops drafting when the cap is reached (it
can overrun by at most the one call in flight). The total is printed at the end, from the
providers' token counts at list price: an estimate, not a bill.

**Forecast sections.** A forecast must not know the future. With no ``--forecast-store``
pattern, forecast sections are "not drafted" (the store path given does not exist), so no
bronze comes from them. With ``--forecast-store ".finetune/fs/{month}/forecast_store.sqlite"``
each month reads its own store (made by ``python -m forecasting.pipeline --as-of <month>``).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting import reviews
from finetuning import nova as config
from finetuning.section_writer import asof

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ("monthly-business-review", "quarterly-business-review")


def bronze_rows(state: dict[str, Any], month: str) -> list[dict[str, Any]]:
    """The sections of one no-gate run that passed every check, as review rows (source bronze)."""
    rec = reviews.review_record(state, state.get("published_path"))
    rec.update(source="bronze", decision="auto", reviewer=None, decided_at=state.get("generated_at"),
               report_month=rec["report_month"] or month, asof_month=month)
    return [r for r in reviews.flatten(rec) if r["draft_text"] and r["draft_ok"]]


@dataclass(frozen=True)
class ReportJob:
    """One report of the replay: the skill, the as-of month and its copy of the warehouse, the
    money left for it (None: free) and its forecast store (None: no store)."""

    skill: str
    month: str
    db: Path
    max_usd: float | None
    forecast_store: str | None


@dataclass(frozen=True)
class Plan:
    """What to replay: the months (None: every replay month), the skills, the full warehouse to
    copy, and a per-month forecast store pattern with ``{month}`` in it (None: no store)."""

    months: list[str] | None = None
    skills: tuple[str, ...] | list[str] = SKILLS
    src: str | Path = asof.WAREHOUSE
    forecast_store: str | None = None


def run_one(provider: Any, job: ReportJob, work: Path) -> dict[str, Any]:
    """One report on the as-of copy ``job.db``, to the end, with no gate. Returns the final state."""
    from agentic_reporting.graph import ReportRequest, build_graph, initial_state
    from agentic_reporting.graph import config as run_config
    thread = f"bronze-{job.skill}-{job.month}"
    graph = build_graph(provider=provider)
    request = ReportRequest(skill=str(ROOT / "skills" / job.skill), db_path=str(job.db),
                            out_dir=str(work / "blobs"), provider=provider.name, no_gate=True,
                            thread=thread, max_usd=job.max_usd,
                            forecast_store=job.forecast_store or str(work / "no-forecast-store.sqlite"))
    graph.invoke(initial_state(request),
                 run_config(thread))
    return graph.get_state(run_config(thread)).values


def run(provider: Any, out: str | Path, max_usd: float, plan: Plan = Plan(),
        echo: Any = print) -> dict[str, Any]:
    """Run each skill once per new period in ``plan.months`` until done or the cap is reached;
    write ``out`` (JSONL). A period outside the replay window, or one already run, is skipped."""
    months, forecast_store = plan.months, plan.forecast_store
    free = getattr(provider, "name", "") == "fake"      # the offline provider costs $0
    if not free and not max_usd > 0:
        raise ValueError("a provider that costs money needs --max-usd above 0")
    rows: list[dict[str, Any]] = []
    spent, runs, stopped = 0.0, 0, None
    seen: set[tuple[str, str]] = set()
    with tempfile.TemporaryDirectory(prefix="bronze-", ignore_cleanup_errors=True) as tmp:
        for skill, month in [(s, m) for s in plan.skills for m in months or asof.months()]:
            left = max_usd - spent
            if not free and left <= 0:
                stopped = f"cost cap ${max_usd:.4f} reached before {skill} {month}"
                break
            db = asof.make_asof_db(month, Path(tmp) / "asof.sqlite", plan.src)
            period = asof.data_month(skill, db)
            in_window = bool(period) and config.REPLAY_FIRST <= period <= config.TEST_LAST
            if not in_window or (skill, period) in seen:
                continue                      # outside the window, or this period is done
            seen.add((skill, period))
            job = ReportJob(skill, month, db, None if free else left,
                            forecast_store.format(month=month) if forecast_store else None)
            state = run_one(provider, job, Path(tmp))
            runs += 1
            cost = float((state.get("budget") or {}).get("spent_usd") or 0.0)
            spent += cost
            got = bronze_rows(state, month)
            rows += got
            echo(f"  {month} {skill:<26} period {period}  {len(got)}/"
                 f"{len(state['spec']['sections'])} sections kept  ${cost:.5f}")
            if state.get("stop_reason") == "budget":
                stopped = f"cost cap ${max_usd:.4f} reached during {skill} {month}"
                break
    n = reviews.write_jsonl(rows, out)
    echo(f"bronze: {n} sections from {runs} reports -> {out}")
    echo(f"cost: ${spent:.5f} estimated (list price, from token counts){'; ' + stopped if stopped else ''}")
    return {"rows": n, "reports": runs, "usd": spent, "stopped": stopped}


def main(argv: list[str] | None = None, provider: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.bronze",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--provider", default="fake",
                    help="fake (default, $0), bedrock-converse, anthropic, bedrock, ollama")
    ap.add_argument("--model", help="the model id (default: the provider's default)")
    ap.add_argument("--max-usd", type=float, required=True,
                    help="hard cap for the whole run, in US dollars (required)")
    ap.add_argument("--out", required=True, help="the bronze JSONL to write")
    ap.add_argument("--first", default=config.REPLAY_FIRST, help="first month (default 2012-01)")
    ap.add_argument("--last", default=config.TEST_LAST, help="last month (default 2013-11)")
    ap.add_argument("--skills", nargs="*", default=list(SKILLS))
    ap.add_argument("--db", default=str(asof.WAREHOUSE), help="the full warehouse to copy")
    ap.add_argument("--forecast-store", metavar="PATTERN",
                    help="a per-month forecast store, with {month} in it (default: none, so "
                         "forecast sections are not drafted)")
    args = ap.parse_args(argv)
    if provider is None:
        from agentic_reporting.providers import get_provider
        provider = get_provider(args.provider, args.model)
    print(f"bronze: provider {provider.name}/{provider.model}, months {args.first}..{args.last}, "
          f"cap ${args.max_usd:.4f}")
    plan = Plan(months=asof.months(args.first, args.last), skills=args.skills, src=args.db,
                forecast_store=args.forecast_store)
    run(provider, args.out, args.max_usd, plan)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
