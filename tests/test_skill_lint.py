"""Lint every shipped report skill (ADR-0017). Runs in CI; adding a skill folder adds its checks.

* the folder has SKILL.md, report.yaml, checks.yaml, golden.json and CHANGELOG.md
  ("no golden, no merge");
* the SKILL.md frontmatter has every key, and its name equals the folder name;
* the skill loads: every file reference resolves, every SQL passes the guard;
* no file in sql/ or prompts/ is left unused, and every file in _shared/sql/ is used;
* golden.json names the same sections as report.yaml, in the same order.

With the sample database present (the skill's ``db:``), every SQL section is also run. That
catches a ``{{ metric: ... }}`` used on a table read through an alias (the expression names
the table in full), and a ``required_facts`` column the query does not return. Forecast-tool
sections are checked against the tool's column contract.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agentic_reporting.agents.report.skills import (
    SkillCard,
    load_skill,
    playbook_folders,
    read_card,
    skill_folders,
)

ROOT = Path(__file__).resolve().parent.parent
SKILLS = skill_folders(ROOT / "skills")
SHARED_SQL = ROOT / "skills" / "_shared" / "sql"
NEEDED = ("SKILL.md", "report.yaml", "checks.yaml", "golden.json", "CHANGELOG.md")


def test_there_is_at_least_one_skill() -> None:
    assert SKILLS, "no skill folders under skills/"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_has_every_file(skill: Path) -> None:
    missing = [f for f in NEEDED if not (skill / f).is_file()]
    assert not missing, f"{skill.name} is missing {missing}"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_frontmatter_is_complete_and_names_the_folder(skill: Path) -> None:
    card = read_card(skill / "SKILL.md")
    assert set(card.model_dump()) == set(SkillCard.model_fields)
    assert all(str(v).strip() for v in card.model_dump().values()), "an empty frontmatter key"
    assert card.name == skill.name


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_loads_and_uses_every_file(skill: Path) -> None:
    loaded = load_skill(skill)            # resolves every reference; the SQL guard runs here
    present = {p.resolve() for folder in ("sql", "prompts") for p in (skill / folder).rglob("*")
               if p.is_file()}
    unused = sorted(p.relative_to(skill.resolve()).as_posix() for p in present - loaded.used)
    assert not unused, f"{skill.name}: files nothing uses: {unused}"


def test_every_shared_file_is_used_by_a_skill() -> None:
    used = set().union(*(load_skill(s).used for s in SKILLS))
    shared = {p.resolve() for p in SHARED_SQL.glob("*") if p.is_file()} if SHARED_SQL.is_dir() else set()
    assert not sorted(p.name for p in shared - used), "a _shared file no skill includes"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_golden_matches_the_report(skill: Path) -> None:
    golden = json.loads((skill / "golden.json").read_text(encoding="utf-8"))
    ids = [s.id for s in load_skill(skill).spec.sections]
    assert [s["id"] for s in golden["sections"]] == ids
    assert all(s["required_fact_prefixes"] for s in golden["sections"]), "a section checks no fact"


# ------------------------------------------------------------------ run against the data
def section_columns(skill: Path) -> dict[str, list[str]]:
    """Each section's column names: SQL sections by running the query on the skill's sample
    database (skips the test when it is absent), tool sections from the tool's contract."""
    loaded = load_skill(skill)
    db = ROOT / (loaded.spec.db or "")
    if not loaded.spec.db or not db.is_file():
        pytest.skip(f"{skill.name}: sample database {loaded.spec.db} not present")
    out: dict[str, list[str]] = {}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        for s in loaded.spec.sections:
            if s.sql:
                try:
                    out[s.id] = [d[0] for d in conn.execute(s.sql).description]
                except sqlite3.Error as e:
                    pytest.fail(f"{skill.name}/{s.id}: {e} (a section using {{{{ metric }}}} must "
                                "read the metric's table without an alias)")
            else:
                out[s.id] = tool_columns(s.source.tool_name)
    finally:
        conn.close()
    return out


def tool_columns(tool: str) -> list[str]:
    try:
        from forecasting.contracts import COLUMNS
    except ImportError:
        pytest.skip("forecasting package not importable")
    return COLUMNS[tool]


def misspelt_facts(skill: Path) -> dict[str, list[str]]:
    """``required_facts`` that are not columns of their section's rows, per section."""
    columns = section_columns(skill)
    wrong = {sid: [c for c in rules.required_facts if c not in columns[sid]]
             for sid, rules in load_skill(skill).checks.sections.items()}
    return {sid: cols for sid, cols in wrong.items() if cols}


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_every_query_runs_and_required_facts_are_columns(skill: Path) -> None:
    assert not (wrong := misspelt_facts(skill)), f"required_facts that are not columns: {wrong}"


def test_the_lint_catches_a_misspelt_required_fact(tmp_path: Path) -> None:
    import shutil
    shutil.copytree(ROOT / "skills" / "_shared", tmp_path / "_shared")
    copy = shutil.copytree(ROOT / "skills" / "monthly-business-review", tmp_path / "mbr-copy")
    card = (copy / "SKILL.md").read_text(encoding="utf-8")
    (copy / "SKILL.md").write_text(card.replace("name: monthly-business-review", "name: mbr-copy"),
                                   encoding="utf-8")
    checks = (copy / "checks.yaml").read_text(encoding="utf-8")
    checks = checks.replace("[sales, margin_pct]", "[sales, margn_pct]").replace("[p50]", "[p5O]")
    (copy / "checks.yaml").write_text(checks, encoding="utf-8")
    assert misspelt_facts(copy) == {"headline": ["margn_pct"], "demand_outlook": ["p5O"]}


# ------------------------------------------------------------------ playbooks (ADR-0035)
PLAYBOOKS = playbook_folders(ROOT / "skills")
PLAYBOOK_NEEDED = ("SKILL.md", "CHANGELOG.md", "agents.yaml", "rules.yaml")


def test_a_playbook_is_never_listed_as_a_report() -> None:
    assert PLAYBOOKS, "no playbook skill under skills/"
    assert not {p.name for p in PLAYBOOKS} & {p.name for p in SKILLS}
    assert all(not (p / "report.yaml").exists() and not (p / "golden.json").exists()
               for p in PLAYBOOKS), "a playbook holds no report files (report_eval would run them)"


@pytest.mark.parametrize("skill", PLAYBOOKS, ids=lambda p: p.name)
def test_playbook_has_every_file_and_loads(skill: Path) -> None:
    from agentic_reporting.agents.investigation.playbook import load_from
    missing = [f for f in PLAYBOOK_NEEDED if not (skill / f).is_file()]
    assert not missing, f"{skill.name} is missing {missing}"
    card = read_card(skill / "SKILL.md")
    assert card.name == skill.name and card.kind == "playbook"
    assert all(str(v).strip() for v in card.model_dump().values()), "an empty frontmatter key"
    load_from(skill)                      # every file validates; unused prompts fail the load


def test_report_eval_reads_only_report_goldens() -> None:
    """The golden folder also holds question sets for other evals. The report eval must not
    read one as a report (it once crashed on ``chat_forecast_questions.json``)."""
    import json

    from eval.report_eval import GOLDEN_DIR, report_goldens

    listed = report_goldens()
    assert listed, "no golden reports found"
    for path, skill in listed:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "sections" in data, f"{path.name} is not a golden report"
        assert ("spec" in data) == (skill is None), path.name
    names = {p.name for p, _ in listed}
    assert not names & {p.name for p in GOLDEN_DIR.glob("*_questions*.json")}
    assert not names & {p.name for p in GOLDEN_DIR.glob("chat_plain_*.json")}
