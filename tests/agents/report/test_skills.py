"""Report skills (ADR-0017): the loader, the includes, the version, the skill's checks, and a
skill run through the graph. Tiny skills are written into ``tmp_path`` over the SYNTHETIC
sales sample; the monthly business review is checked against a snapshot of its old spec."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_reporting.agents.report.draft import DRAFT_PROMPT
from agentic_reporting.agents.report.graph import ReportRequest, build_graph, config, initial_state
from agentic_reporting.agents.report.run import main
from agentic_reporting.agents.report.skill_checks import SkillChecks, has_word, skill_problems
from agentic_reporting.agents.report.skills import SkillError, catalog, load_skill, skill_version
from agentic_reporting.agents.report.skills import main as skills_cli
from agentic_reporting.core import audit
from agentic_reporting.core.providers.fake import FABRICATED, FabricatingProvider, FactsFakeProvider
from agentic_reporting.core.store import open_store
from conftest import SALES_SPEC

ROOT = Path(__file__).resolve().parents[3]
MBR = ROOT / "skills" / "monthly-business-review"
AW_DB = ROOT / "samples" / "adventureworks.sqlite"
SNAPSHOT = Path(__file__).resolve().parents[2] / "data" / "monthly_business_review_facts.json"

CARD = """---
name: {name}
description: A tiny test report.
owner: test-team
schedule: never
audience: tests
---

Notes for people. This text never reaches the model.
"""
REPORT = """title: Tiny report
style: prompts/style.md
sections:
  - id: by_region
    heading: Revenue by region
    sql: sql/by_region.sql
    prompt: prompts/by_region.md
    max_words: 80
"""
SQL = """WITH {{ include: _latest.sql }}
SELECT region, ROUND(SUM(revenue), 2) AS revenue, SUM(units) AS units
FROM orders JOIN latest ON substr(order_date, 1, 7) = latest.m
GROUP BY region ORDER BY revenue DESC
"""
LATEST = "latest AS (SELECT MAX(substr(order_date, 1, 7)) AS m FROM orders)\n"
CHECKS = """all_sections:
  forbidden_words: [guaranteed]
sections:
  by_region:
    required_facts: [revenue]
"""


def make_skill(root: Path, name: str = "tiny-report", **override: str) -> Path:
    """Write a small valid skill; ``override`` replaces a file by its relative path."""
    files = {"SKILL.md": CARD.format(name=name), "report.yaml": REPORT,
             "sql/by_region.sql": SQL, "sql/_latest.sql": LATEST,
             "prompts/by_region.md": "Say which region led.\n",
             "prompts/style.md": "Plain English.\n", "checks.yaml": CHECKS,
             "golden.json": "{}\n", "CHANGELOG.md": "- created\n"}
    files.update({k.replace("__", "/"): v for k, v in override.items()})
    skill = root / name
    for rel, text in files.items():
        (skill / rel).parent.mkdir(parents=True, exist_ok=True)
        (skill / rel).write_bytes(text.encode("utf-8"))
    return skill


# ------------------------------------------------------------------ the prompt stays cacheable
def test_the_draft_system_prompt_is_pinned_byte_for_byte() -> None:
    """Prompt caching needs the system prompt unchanged; skills add text only to the user turn."""
    assert hashlib.sha256(DRAFT_PROMPT.text.encode()).hexdigest() == (
        "353212a30c6df33b01979b709474bc2fd93ad470df6d43bbdc8334d7318510c6")


# ------------------------------------------------------------------ catalog
def test_catalog_reads_frontmatter_only_and_skips_underscore_folders(tmp_path: Path) -> None:
    make_skill(tmp_path, "tiny-report", **{"report.yaml": "not: [valid"})   # broken, unread
    make_skill(tmp_path, "_shared")
    [card] = catalog(tmp_path)
    assert card.name == "tiny-report" and card.owner == "test-team"


def test_the_shipped_catalog_lists_the_monthly_review() -> None:
    assert "monthly-business-review" in [c.name for c in catalog(ROOT / "skills")]


# ------------------------------------------------------------------ loading
def test_load_gives_the_same_report_spec_with_style_added(tmp_path: Path) -> None:
    skill = load_skill(make_skill(tmp_path))
    [sec] = skill.spec.sections
    assert sec.prompt == "Say which region led.\n\nPlain English."
    assert sec.sql.startswith("WITH latest AS (SELECT MAX") and "{{" not in sec.sql
    assert len(skill.version) == 64 and skill.name == "tiny-report"


@pytest.mark.parametrize("ref, why", [
    ("../outside.sql", "without '..'"),
    ("sql/../../x.sql", "without '..'"),
    ("/etc/passwd", "relative path"),
    ("prompts/by_region.md", "must be a file under sql/"),
    ("sql/missing.sql", "does not exist"),
])
def test_file_references_must_stay_inside_their_folder(tmp_path: Path, ref: str, why: str) -> None:
    skill = make_skill(tmp_path, **{"report.yaml": REPORT.replace("sql/by_region.sql", ref)})
    with pytest.raises(SkillError, match=why):
        load_skill(skill)


@pytest.mark.parametrize("sql, why", [
    ("WITH {{ forecast: p50 }} SELECT 1", "unknown directive"),
    ("SELECT {{ metric: revenue }} FROM orders", "unknown metric 'revenue'"),
    ("WITH {{ include _latest.sql }} SELECT 1", "not a valid directive"),
    ("WITH {{ include: nope.sql }} SELECT 1", "not found"),
    ("WITH {{ include: ../x.sql }} SELECT 1", "plain .sql file name"),
])
def test_only_two_directives_exist(tmp_path: Path, sql: str, why: str) -> None:
    with pytest.raises(SkillError, match=why):
        load_skill(make_skill(tmp_path, **{"sql__by_region.sql": sql}))


def test_includes_come_from_shared_and_do_not_nest(tmp_path: Path) -> None:
    skill = make_skill(tmp_path)
    (skill / "sql" / "_latest.sql").unlink()
    shared = tmp_path / "_shared" / "sql"
    shared.mkdir(parents=True)
    (shared / "_latest.sql").write_text(LATEST, encoding="utf-8")
    before = load_skill(skill).version
    (shared / "_latest.sql").write_text(LATEST.replace("MAX", "max"), encoding="utf-8")
    assert load_skill(skill).version != before            # a shared file is part of the version
    (shared / "_latest.sql").write_text("{{ include: _other.sql }}", encoding="utf-8")
    with pytest.raises(SkillError, match="may not use"):
        load_skill(skill)


def test_unsafe_sql_in_a_skill_is_refused_by_the_same_guard(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="forbidden keyword DELETE"):
        load_skill(make_skill(tmp_path, **{"sql__by_region.sql": "SELECT 1 FROM t WHERE x = 'delete'"}))


def test_the_folder_name_must_equal_the_frontmatter_name(tmp_path: Path) -> None:
    skill = make_skill(tmp_path)
    (skill / "SKILL.md").write_text(CARD.format(name="other-name"), encoding="utf-8")
    with pytest.raises(SkillError, match="must equal its folder name"):
        load_skill(skill)


def test_version_changes_with_any_file_and_ignores_line_endings(tmp_path: Path) -> None:
    skill = make_skill(tmp_path)
    v1 = skill_version(skill)
    crlf = skill / "CHANGELOG.md"
    crlf.write_bytes(crlf.read_bytes().replace(b"\n", b"\r\n"))
    assert skill_version(skill) == v1                      # Windows and Linux agree
    crlf.write_bytes(b"- created\n- changed\n")
    assert skill_version(skill) != v1                      # even a people-only file counts


# ------------------------------------------------------------------ checks.yaml
@pytest.mark.parametrize("checks", [
    "tolerance: 0.5\nsections: {by_region: {}}\n",
    "sections:\n  by_region: {skip_number_check: true}\n",
    "all_sections: {rel_tol: 0.1}\nsections: {by_region: {}}\n",
])
def test_a_skill_cannot_loosen_the_number_checker(tmp_path: Path, checks: str) -> None:
    """Rule 1: there is no key for it, and an unknown key fails the load."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        load_skill(make_skill(tmp_path, **{"checks.yaml": checks}))


def test_checks_must_list_exactly_the_report_sections(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must list every section"):
        load_skill(make_skill(tmp_path, **{"checks.yaml": "sections: {}\n"}))
    with pytest.raises(ValueError, match="does not have"):
        load_skill(make_skill(tmp_path, **{"checks.yaml": "sections: {by_region: {}, ghost: {}}\n"}))
    empty = load_skill(make_skill(tmp_path, **{"checks.yaml": "sections:\n  by_region:\n"}))
    assert empty.checks.sections["by_region"].required_facts == []   # explicit "no extra rules"


def test_skill_rules_are_whole_word_and_any_case() -> None:
    rules = SkillChecks.model_validate({
        "all_sections": {"forbidden_words": ["guaranteed"]},
        "sections": {"s": {"required_facts": ["p50"],
                           "hedge": {"any_of": ["forecast", "expected"], "none_of": ["will"]}}}})
    good = "Units are Expected to reach 570. Goodwill is unguaranteed."
    assert skill_problems(rules, "s", good, {"570": "p50[0]"}) == []
    bad = skill_problems(rules, "s", "Units WILL reach 570, Guaranteed.", {"570": "p90[0]"})
    assert bad == ["skill rule: remove the word 'guaranteed'",
                   "skill rule: write at least one number from the p50 column, and cite it",
                   "skill rule: this is a forecast; use one of the words 'forecast', 'expected'",
                   "skill rule: this is a forecast; do not use the word 'will'"]
    assert has_word("is expected to", "is expected to") and not has_word("goodwill", "will")


# ------------------------------------------------------------------ a skill through the graph
class SaysGuaranteed(FactsFakeProvider):
    """Writes a forbidden word on the first draft only; the repair gets a clean answer."""

    def alter(self, text: str, messages: list[dict]) -> str:
        from agentic_reporting.core.providers.fake import is_repair
        return text if is_repair(messages) else f"{text} Growth is guaranteed."


def run_skill(tmp_path: Path, db: Path, provider, skill: Path, no_gate: bool = True) -> dict:
    graph = build_graph(provider=provider)
    request = ReportRequest(db_path=str(db), out_dir=str(tmp_path / "out"), provider=provider.name,
                            no_gate=no_gate, thread="s", skill=str(skill))
    graph.invoke(initial_state(request), config("s"))
    return graph.get_state(config("s")).values


def test_a_fabricated_number_in_a_skill_report_is_still_caught(tmp_path: Path, sales_db: Path) -> None:
    state = run_skill(tmp_path, sales_db, FabricatingProvider(), make_skill(tmp_path))
    assert FABRICATED in state["checks"]["by_region"]["unsupported"]
    md = Path(state["published_path"]).read_text(encoding="utf-8")
    assert FABRICATED not in md and "[unverified]" in md


def test_a_broken_skill_rule_gets_the_one_repair(tmp_path: Path, sales_db: Path) -> None:
    provider = SaysGuaranteed()
    state = run_skill(tmp_path, sales_db, provider, make_skill(tmp_path))
    assert state["repaired"] == ["by_region"] and len(provider.calls) == 2
    repair_prompt = provider.calls[1]["messages"][-1]["content"]
    assert "skill rule: remove the word 'guaranteed'" in repair_prompt
    assert state["checks"]["by_region"]["ok"] and state["checks"]["by_region"]["skill_problems"] == []


class AlwaysGuaranteed(FactsFakeProvider):
    def alter(self, text: str, messages: list[dict]) -> str:
        return f"{text} Growth is guaranteed."


def test_a_skill_rule_still_broken_is_shown_at_the_gate(tmp_path: Path, sales_db: Path, capsys) -> None:
    skill = make_skill(tmp_path)
    args = ["--skill", str(skill), "--db", str(sales_db), "--thread", "g", "--out",
            str(tmp_path / "out"), "--checkpoint-db", str(tmp_path / "cp.sqlite")]
    assert main(args, provider=AlwaysGuaranteed()) == 0
    out = capsys.readouterr().out
    assert "PAUSED thread=g" in out
    assert "skill checks failed [by_region]: skill rule: remove the word 'guaranteed'" in out

    graph = build_graph(provider=AlwaysGuaranteed())          # what a web gate would read
    request = ReportRequest(db_path=str(sales_db), out_dir=str(tmp_path / "o2"), thread="g2",
                            skill=str(skill))
    graph.invoke(initial_state(request), config("g2"))
    [task] = graph.get_state(config("g2")).tasks
    shown = task.interrupts[0].value
    assert shown["skill_problems"] == {"by_region": ["skill rule: remove the word 'guaranteed'"]}
    assert shown["citation_problems"] == {} and shown["unsupported"] == {}


def test_a_plain_spec_has_no_skill_checks(tmp_path: Path, sales_db: Path) -> None:
    graph = build_graph(provider=FactsFakeProvider())
    request = ReportRequest(str(SALES_SPEC), db_path=str(sales_db), out_dir=str(tmp_path),
                            no_gate=True, thread="p")
    graph.invoke(initial_state(request), config("p"))
    state = graph.get_state(config("p")).values
    assert state["skill"] is None and state["skill_checks"] is None
    assert all("skill_problems" not in c for c in state["checks"].values())
    assert "_spec `sales_mbr` version `sha256:" in Path(state["published_path"]).read_text(encoding="utf-8")


def test_resume_uses_the_skill_as_loaded_even_if_it_changed(tmp_path: Path, sales_db: Path,
                                                           capsys) -> None:
    """Same as a spec today: ``load`` ran before the pause and its result is in the checkpoint.
    A file changed while the run waits at the gate is NOT picked up and NOT reported: the run
    publishes what the reviewer saw, under the version that was loaded."""
    skill = make_skill(tmp_path / "skills")
    cp = ["--checkpoint-db", str(tmp_path / "cp.sqlite"), "--out", str(tmp_path / "out")]
    assert main(["--skill", str(skill), "--db", str(sales_db), "--thread", "r", *cp],
                provider=FactsFakeProvider()) == 0
    loaded = load_skill(skill).version
    (skill / "prompts" / "by_region.md").write_text("A different instruction.\n", encoding="utf-8")
    assert load_skill(skill).version != loaded
    capsys.readouterr()
    assert main(["--resume", "--thread", "r", "--decision", "approve", "--role", "approver",
                 *cp]) == 0
    assert "PUBLISHED " in capsys.readouterr().out
    [row] = audit.recent(open_store(f"sqlite:///{tmp_path / 'state.sqlite'}"))
    assert row["spec"] == "tiny-report" and row["spec_version"] == loaded
    page = next((tmp_path / "out" / "reports" / "tiny-report").glob("*.md")).read_text(encoding="utf-8")
    assert f"_skill `tiny-report` version `sha256:{loaded[:12]}`" in page


# ------------------------------------------------------------------ CLI
def test_skills_cli_list_and_show(capsys) -> None:
    assert skills_cli(["--root", str(ROOT / "skills"), "list"]) == 0
    assert "monthly-business-review" in capsys.readouterr().out
    assert skills_cli(["--root", str(ROOT / "skills"), "show", "monthly-business-review"]) == 0
    out = capsys.readouterr().out
    assert "version sha256:" in out and "demand_outlook" in out and "forecast.get_forecast" in out
    assert skills_cli(["--root", str(ROOT / "skills"), "show", "no-such-skill"]) == 1


def test_run_takes_a_spec_or_a_skill_not_both(tmp_path: Path, capsys) -> None:
    cp = ["--checkpoint-db", str(tmp_path / "cp.sqlite")]
    with pytest.raises(SystemExit):
        main(["--spec", str(SALES_SPEC), "--skill", "monthly-business-review", *cp])
    assert "not allowed with argument" in capsys.readouterr().err
    with pytest.raises(SystemExit):            # a typo stops before any thread is made
        main(["--skill", "no-such-skill", *cp])
    assert "no skill at" in capsys.readouterr().err


# ------------------------------------------------------------------ the conversion kept the facts
@pytest.mark.skipif(not AW_DB.is_file(), reason="AdventureWorks sample not loaded "
                    "(python samples/load_adventureworks.py)")
def test_monthly_review_skill_returns_the_same_rows_as_the_old_spec() -> None:
    """``tests/data/monthly_business_review_facts.json`` was captured from ``specs/aw_monthly.yaml``
    before it was deleted: every SQL section's columns and rows, exactly.

    It holds the six SQL sections only. The forecast section (``demand_outlook``) reads the
    forecast tool, not SQL, so it was never in the snapshot. On 5 Dec 2026 that section changed
    on purpose from total units to the four product categories (``level: category``). The
    snapshot file did not change, so the proof for the six SQL sections stands byte for byte."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    skill = load_skill(MBR)
    conn = sqlite3.connect(f"file:{AW_DB.as_posix()}?mode=ro", uri=True)
    try:
        got = {}
        for s in skill.spec.sections:
            if s.sql:
                cur = conn.execute(s.sql)
                got[s.id] = {"columns": [d[0] for d in cur.description],
                             "rows": [list(r) for r in cur.fetchall()]}
    finally:
        conn.close()
    assert got == snapshot


def test_monthly_review_skill_copies_cleanly(tmp_path: Path) -> None:
    """The skill loads from any skills folder that also has its _shared/ includes."""
    copy = shutil.copytree(MBR, tmp_path / "monthly-business-review")
    with pytest.raises(SkillError, match="_complete_through.sql' not found"):
        load_skill(copy)
    shutil.copytree(MBR.parent / "_shared", tmp_path / "_shared")
    assert load_skill(copy).version == load_skill(MBR).version


# ------------------------------------------------------------------ governed metrics (phase 2)
METRIC_SQL = """WITH {{ include: _latest.sql }}
SELECT region, {{ metric: net_revenue }} AS revenue, SUM(units) AS units
FROM orders JOIN latest ON substr(order_date, 1, 7) = latest.m
GROUP BY region ORDER BY revenue DESC
"""


def test_the_metric_directive_pastes_the_governed_expression(tmp_path: Path, sales_db: Path) -> None:
    skill = load_skill(make_skill(tmp_path, **{"sql__by_region.sql": METRIC_SQL}))
    sql = skill.spec.sections[0].sql
    assert "(ROUND(SUM(orders.revenue), 2)) AS revenue" in sql
    assert skill.metrics == {"by_region": ["net_revenue"]}
    conn = sqlite3.connect(f"file:{sales_db.as_posix()}?mode=ro", uri=True)
    try:
        assert conn.execute(sql).fetchall()                # it runs on the sample
        aliased = sql.replace("FROM orders JOIN", "FROM orders AS o JOIN")
        with pytest.raises(sqlite3.OperationalError, match="no such column: orders.revenue"):
            conn.execute(aliased)                          # the wrong use the lint catches
    finally:
        conn.close()


def test_version_follows_the_metrics_a_skill_uses_and_only_those(tmp_path: Path,
                                                                 monkeypatch) -> None:
    from agentic_reporting.data import schema_graph
    real = schema_graph.load_metrics()
    skill = make_skill(tmp_path, **{"sql__by_region.sql": METRIC_SQL})
    v1 = load_skill(skill).version

    def edited(name: str, expression: str):
        return lambda *a, **k: [m.model_copy(update={"expression": expression})
                                if m.name == name else m for m in real]

    monkeypatch.setattr(schema_graph, "load_metrics", edited("orders", "COUNT(orders.order_id)"))
    assert load_skill(skill).version == v1                 # a metric it does not use
    monkeypatch.setattr(schema_graph, "load_metrics",
                        edited("net_revenue", "ROUND(SUM(orders.revenue), 1)"))
    assert load_skill(skill).version != v1                 # a definition it uses changed


def test_skills_show_lists_governed_metrics(capsys) -> None:
    assert skills_cli(["--root", str(ROOT / "skills"), "show", "monthly-business-review"]) == 0
    out = capsys.readouterr().out
    assert "governed metrics: total_sales, gross_margin_pct, total_orders" in out
    assert "governed metrics: none" in out                 # decisions and trend keep their own


# ------------------------------------------------------------------ a broken rule is visible
def test_a_broken_rule_is_marked_on_the_published_page(tmp_path: Path, sales_db: Path,
                                                       capsys) -> None:
    args = ["--skill", str(make_skill(tmp_path)), "--db", str(sales_db), "--no-gate",
            "--out", str(tmp_path / "out"), "--checkpoint-db", str(tmp_path / "cp.sqlite")]
    assert main(args, provider=AlwaysGuaranteed()) == 0
    assert "0 unverified, 1 rule not met\n" in capsys.readouterr().out   # singular (run.py)
    md_path = next((tmp_path / "out" / "reports" / "tiny-report").glob("*.md"))
    md, page = md_path.read_text(encoding="utf-8"), md_path.with_suffix(".html").read_text(encoding="utf-8")
    assert "> **Rule not met:** remove the word 'guaranteed'" in md
    assert "0 unverified · 1 rule not met_" in md         # singular for one (render.py)
    assert '<p class="rule">' in page and "Rule not met: remove the word &#x27;guaranteed&#x27;" in page
    assert "<span>1 rule not met</span>" in page        # singular (render_html.py)


def test_a_clean_skill_page_says_zero_rules_not_met(tmp_path: Path, sales_db: Path) -> None:
    state = run_skill(tmp_path, sales_db, FactsFakeProvider(), make_skill(tmp_path))
    md = Path(state["published_path"]).read_text(encoding="utf-8")
    assert "0 unverified · 0 rules not met_" in md and "Rule not met" not in md
    page = Path(state["published_path"]).with_suffix(".html").read_text(encoding="utf-8")
    assert "<span>0 rules not met</span>" in page        # plural for zero (render_html.py)
