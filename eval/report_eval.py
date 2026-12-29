"""Golden-report eval: the CI gate for the whole pipeline.

    python -m eval.report_eval --fake

For every golden file in ``eval/datasets/golden/`` it builds the SYNTHETIC sample database in
a temp dir and runs the real graph (load → query → draft → check → repair → render →
publish, with ``--no-gate``) three times:

1. ``FactsFakeProvider``: the published report must contain every golden section, with
   zero ``[unverified]`` marks; every number in each section's text must appear in that
   section's Sources table; each section's Sources must cite the golden fact-key prefixes.
2. ``FabricatingProvider(repairable=True)``: the first draft of every section carries a
   made-up number; the checker must catch it, the repair must clear it, and the published
   report must again have zero unverified numbers and no trace of the fabricated value.
3. ``FabricatingProvider()``: the model keeps fabricating through the repair; the made-up
   number must never reach the page. Every section must publish it as ``[unverified]``.

A golden file with ``"forecast_store": "fixture"`` also gets the fixture forecast store
(``eval/fixture_store.py``, literal numbers) in the temp dir, passed to the graph, so
its forecast sections are fetched over the in-process MCP client. Their numbers go through the
same checks, and each must show its provenance line.

Report skills (ADR-0017) are evaluated the same way: every ``skills/<name>/golden.json`` runs
that skill folder through the same three providers. A skill golden has no ``spec`` key (the
folder is the spec), and its ``sample`` may be ``adventureworks``: the downloaded sample at
``samples/adventureworks.sqlite`` (``python samples/load_adventureworks.py``), opened read-only.
In the clean runs a skill's own rules (``checks.yaml``) must pass too.

``--fake`` proves the pipeline and the checker, not a model's prose. Exit 1 on any failure.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
GOLDEN_DIR = Path(__file__).resolve().parent / "datasets" / "golden"
SKILLS_DIR = ROOT / "skills"
AW_DB = ROOT / "samples" / "adventureworks.sqlite"
SOURCE_ROW_RE = re.compile(r"^\| `([^`]+)` \| (.+) \|$")
FORECAST_STORES = ("fixture",)


def load_golden(path: Path, skill: Path | None = None) -> dict[str, Any]:
    """A golden file. For a skill's ``golden.json`` pass its folder: the golden then names the
    skill instead of a spec file, and may use the AdventureWorks sample."""
    g = json.loads(path.read_text(encoding="utf-8"))
    if skill is not None:
        g = {**g, "skill": str(skill), "name": skill.name}
    try:
        if skill is None:
            assert isinstance(g["spec"], str) and g["sample"] in ("sales", "ops")
            g["name"] = Path(g["spec"]).stem
        else:
            assert "spec" not in g and g["sample"] in ("sales", "ops", "adventureworks")
        assert g.get("forecast_store") in (None, *FORECAST_STORES)
        for s in g["sections"]:
            assert isinstance(s["id"], str) and isinstance(s["heading"], str)
            assert all(isinstance(p, str) for p in s["required_fact_prefixes"])
    except (AssertionError, KeyError, TypeError) as e:
        raise ValueError(f"{path.name}: malformed golden file ({e!r})") from e
    return g


def build_sample(kind: str, where: Path) -> Path:
    """The synthetic samples are built fresh; AdventureWorks is the downloaded file, read-only."""
    if kind == "adventureworks":
        if not AW_DB.is_file():
            raise FileNotFoundError(f"missing {AW_DB}: run python samples/load_adventureworks.py")
        return AW_DB
    from samples import make_ops_db, make_sales_db
    builder = make_sales_db if kind == "sales" else make_ops_db
    return builder.build(where / f"{kind}.sqlite")


def build_forecast_store(kind: str | None, where: Path) -> Path | None:
    """The forecast store a golden asks for, or None. Only the fixture store exists today."""
    if kind is None:
        return None
    from eval.fixture_store import build_store
    return build_store(where / "forecast_store.sqlite")


def without_provenance(text: str) -> str:
    """Section text minus its forecast provenance line (run id, hash, months): that line is
    drawn by code from the tool's meta, not written by the model, so it is not checked."""
    from agentic_reporting.agents.report.render import FORECAST_PREFIX
    return "\n".join(line for line in text.splitlines()
                     if not line.startswith(f"_{FORECAST_PREFIX} ")).strip()


def parse_report(md: str) -> tuple[dict[str, str], dict[str, dict[str, float]]]:
    """``({heading: section text}, {heading: {fact_key: value}})`` from a published report."""
    body, _, rest = md.partition("\n---\n")
    sections: dict[str, str] = {}
    for block in re.split(r"(?m)^## ", body)[1:]:
        heading, _, text = block.partition("\n")
        sections[heading.strip()] = without_provenance(text)
    sources: dict[str, dict[str, float]] = {}
    current = None
    for line in rest.splitlines():
        if line.startswith("### "):
            current = line[4:].strip()
            sources[current] = {}
        elif current and (m := SOURCE_ROW_RE.match(line.strip())):
            sources[current][m.group(1)] = float(m.group(2))
    return sections, sources


def run_once(golden: dict[str, Any], db: Path, out: Path, provider: Any,
             forecast_store: Path | None = None) -> dict[str, Any]:
    from agentic_reporting.agents.report.graph import ReportRequest, build_graph, config, initial_state

    graph = build_graph(provider=provider)
    thread = f"eval-{golden['name']}-{type(provider).__name__}"
    spec = "" if golden.get("skill") else str(ROOT / golden["spec"])
    request = ReportRequest(spec, db_path=str(db), out_dir=str(out),
                            provider=provider.name, no_gate=True, thread=thread,
                            state_store=f"sqlite:///{out / 'audit.sqlite'}",
                            forecast_store=str(forecast_store) if forecast_store else None,
                            skill=golden.get("skill"))
    graph.invoke(initial_state(request),
                 config(thread))
    return graph.get_state(config(thread)).values


def check_clean(golden: dict[str, Any], state: dict[str, Any], label: str) -> list[str]:
    """Failures for a run that must publish with zero unverified numbers."""
    from agentic_reporting.agents.report.graph import skill_problems_by_section
    from agentic_reporting.core.providers.fake import FABRICATED

    fails: list[str] = []
    path = state.get("published_path")
    if not path or not Path(path).is_file():
        return [f"{label}: no published report"]
    md = Path(path).read_text(encoding="utf-8")
    sections, sources = parse_report(md)
    for sid, problems in skill_problems_by_section(state).items():
        fails.append(f"{label}: {sid}: skill checks failed: {problems}")
    ids = [s["id"] for s in state["spec"]["sections"]]
    want = [s["id"] for s in golden["sections"]]
    if ids != want:
        fails.append(f"{label}: spec sections {ids} != golden {want}")
    if state.get("unverified") or "[unverified]" in md:
        fails.append(f"{label}: {len(state.get('unverified', []))} unverified number(s)")
    if FABRICATED in md:
        fails.append(f"{label}: fabricated value {FABRICATED} reached the page")
    for g in golden["sections"]:
        text = sections.get(g["heading"])
        if text is None:
            fails.append(f"{label}: section {g['id']!r} ({g['heading']}) missing")
            continue
        fails += section_number_problems(g, text, sources.get(g["heading"], {}), state, label)
    return fails + check_provenance(state, md, label)


def section_number_problems(g: dict[str, Any], text: str, cited: dict[str, Any],
                            state: dict[str, Any], label: str) -> list[str]:
    """One section's failures: a number not in its Sources, a required fact not cited."""
    from agentic_reporting.core.check import scan, with_row_count
    fails = []
    # The row count is a fact the checker allows ("the five models" when five rows came
    # back) but Sources do not list, so add it here too (with_row_count, as check.py does).
    q = state["queries"][g["id"]]
    facts = with_row_count(cited, len(q.get("rows", [])))
    dates_ok = q["dates_ok"]
    stray = [h.token for h in scan(text, facts, dates_ok) if h.fact_key is None]
    if stray:
        fails.append(f"{label}: {g['id']}: numbers not in Sources: {stray}")
    for prefix in g["required_fact_prefixes"]:
        if not any(k.startswith(prefix) for k in facts):
            fails.append(f"{label}: {g['id']}: Sources cite no {prefix}…] fact")
    return fails


def check_provenance(state: dict[str, Any], md: str, label: str) -> list[str]:
    """Every forecast section was fetched and shows its provenance line on the page."""
    from agentic_reporting.agents.report.render import forecast_line

    fails: list[str] = []
    for sec in state["spec"]["sections"]:
        if not sec.get("source"):
            continue
        meta = (state.get("forecast_meta") or {}).get(sec["id"])
        why = (state.get("fetch_failures") or {}).get(sec["id"])
        if meta is None or why:
            fails.append(f"{label}: {sec['id']}: forecast not fetched ({why or 'no meta'})")
        elif forecast_line(meta) not in md:
            fails.append(f"{label}: {sec['id']}: no provenance line under the section")
    return fails


def check_fabricating(golden: dict[str, Any], state: dict[str, Any], label: str) -> list[str]:
    """Failures for a run whose model fabricates through the repair."""
    from agentic_reporting.core.providers.fake import FABRICATED

    fails: list[str] = []
    path = state.get("published_path")
    if not path or not Path(path).is_file():
        return [f"{label}: no published report"]
    md = Path(path).read_text(encoding="utf-8")
    n = len(golden["sections"])
    if FABRICATED in md:
        fails.append(f"{label}: fabricated value {FABRICATED} reached the page")
    marked = {u["section"] for u in state.get("unverified", [])}
    if len(marked) != n or md.count("[unverified]") < n:
        fails.append(f"{label}: expected every one of {n} sections marked [unverified], "
                     f"got {sorted(marked)}")
    if sorted(state.get("repaired", [])) != sorted(g["id"] for g in golden["sections"]):
        fails.append(f"{label}: repair did not run for every section")
    return fails


def report_goldens() -> list[tuple[Path, Path | None]]:
    """Every golden REPORT: ``(file, None)`` for a plain spec, ``(file, skill folder)`` for a
    skill. The golden folder also holds question sets for the other evals (chat, forecast
    chat, schema linking, documents), the plain-words reader sets (``chat_plain_*``) and the
    demand agent's contract cases (``*_cases.json``); they are not reports, so they are left
    out here."""
    plain = [(p, None) for p in sorted(GOLDEN_DIR.glob("*.json"))
             if "_questions" not in p.name and not p.name.startswith("chat_plain_")
             and not p.name.endswith("_cases.json")]
    skills = [(p, p.parent) for p in sorted(SKILLS_DIR.glob("*/golden.json"))
              if not p.parent.name.startswith("_")]
    return [*plain, *skills]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true",
                    help="offline providers only (the only mode today; required)")
    args = ap.parse_args(argv)
    if not args.fake:
        ap.error("pass --fake (a real-provider golden run is not implemented yet)")

    from agentic_reporting.core.providers.fake import FabricatingProvider, FactsFakeProvider

    goldens = report_goldens()
    if not goldens:
        print(f"REPORT-EVAL FAIL: no golden files in {GOLDEN_DIR}")
        return 1
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="report-eval-") as tmp:
        tmpdir = Path(tmp)
        for gpath, skill in goldens:
            golden = load_golden(gpath, skill)
            name = golden["name"]
            try:
                db = build_sample(golden["sample"], tmpdir / "data")
            except FileNotFoundError as e:
                failures.append(f"{name}: {e}")
                print(f"  FAIL {name:<30} {e}")
                continue
            store = build_forecast_store(golden.get("forecast_store"), tmpdir / "forecast")
            runs = [
                ("facts", FactsFakeProvider(), check_clean),
                ("fabricate-once", FabricatingProvider(repairable=True), check_clean),
                ("fabricate-always", FabricatingProvider(), check_fabricating),
            ]
            for tag, provider, checker in runs:
                label = f"{name}/{tag}"
                state = run_once(golden, db, tmpdir / tag, provider, store)
                fails = checker(golden, state, label)
                failures += fails
                print(f"  {'ok  ' if not fails else 'FAIL'} {label:<30} "
                      f"{len(state['spec']['sections'])} sections · "
                      f"{state.get('numbers_checked', 0)} numbers checked · "
                      f"{len(state.get('unverified', []))} unverified · "
                      f"repaired {len(state.get('repaired', []))} · "
                      f"{provider.name}/{provider.model} {len(provider.calls)} calls")
    for f in failures:
        print(f"  - {f}")
    if failures:
        print(f"REPORT-EVAL FAIL ({len(failures)} failure(s))")
        return 1
    print(f"REPORT-EVAL PASS ({len(goldens)} golden reports × 3 providers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
