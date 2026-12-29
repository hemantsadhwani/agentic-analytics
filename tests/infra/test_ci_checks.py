"""What CI decides in code (``infra/ci_checks.py``) and that ``ci.yml`` uses it. Offline: git runs in a
folder made for the test."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra"))

import ci_checks  # noqa: E402

ALWAYS = {"changes", "lint"}      # these two run on every change; every other job needs a product change
JOBS: dict[str, Any] = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))["jobs"]


def runs(job: str) -> str:
    return "\n".join(str(step.get("run", "")) for step in JOBS[job]["steps"])


# --- what is only a document --------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "docs/adr/0056-feedback-record.md", "docs/images/flow.png", "README.md", "CLAUDE.md", "samples/README.md",
    "agentic_reporting/workflows/tower/README.md", "docs/CODEMAP.md"])
def test_a_document_is_only_a_document(path: str) -> None:
    assert ci_checks.is_document(path)


@pytest.mark.parametrize("path", [
    "agentic_reporting/core/ops.py", "web/src/app.tsx", ".github/workflows/ci.yml",
    "agentic_reporting/agents/sales_chat/prompts/answer.md",      # a prompt is Markdown, and is the product
    "demand_agent/prompts/note.md", "skills/monthly-business-review/SKILL.md",
    "specs/data_notes/adventureworks.md", "eval/results/parser_bench.md",
    "docs/examples/aw_monthly_2013-11.html", "docs/guide/agent_yaml_template.yaml"])
def test_text_the_product_or_a_test_reads_counts_as_code(path: str) -> None:
    assert not ci_checks.is_document(path)


def test_every_document_that_code_or_a_test_opens_is_known() -> None:
    """A new ``ROOT / "docs" / ...`` in the code needs its line in READ_BY_CODE, or CI would skip its test."""
    opened = set()
    folders = ("agentic_reporting", "demand_agent", "eval", "forecasting", "sales_pipeline", "infra", "tests")
    for folder in folders:
        for file in (ROOT / folder).rglob("*.py"):
            for tail in re.findall(r'ROOT / "docs"((?: / "[^"]+")+)', file.read_text("utf-8")):
                opened.add("/".join(["docs", *re.findall(r'"([^"]+)"', tail)]))
    assert opened and not [path for path in opened if "." in path and ci_checks.is_document(path)]


def git(folder: Path, *words: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    done = subprocess.run(["git", *identity, *words], cwd=folder, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def commit(folder: Path, **files: str) -> str:
    for name, text in files.items():
        (folder / f"{name}.{'py' if name == 'code' else 'md'}").write_text(text, encoding="utf-8")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "x")
    return git(folder, "rev-parse", "HEAD")


def test_the_whole_change_is_looked_at_and_an_unknown_base_runs_everything(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    start = commit(tmp_path, code="a = 1\n", notes="one\n")
    changed = commit(tmp_path, code="a = 2\n")
    commit(tmp_path, notes="two\n")
    assert ci_checks.product_changed(start, tmp_path)            # code in an earlier commit still counts
    assert not ci_checks.product_changed(changed, tmp_path)      # only the notes since then
    for unknown in ("", "0" * 40, "f" * 40):                     # a first push, a base that is gone
        assert ci_checks.product_changed(unknown, tmp_path)


# --- a skipped test is a test that did not run ----------------------------------------------------

def results(tmp_path: Path, *reasons: str) -> Path:
    skipped = "".join(f'<testcase classname="t" name="n{i}"><skipped message="{reason}"/></testcase>'
                      for i, reason in enumerate(reasons))
    file = tmp_path / "tests.xml"
    ran = '<testcase classname="t" name="ran"/>'
    file.write_text(f"<testsuites><testsuite>{ran}{skipped}</testsuite></testsuites>", encoding="utf-8")
    return file


def test_only_a_test_that_needs_a_real_server_may_skip(tmp_path: Path) -> None:
    fine = results(tmp_path, "TEST_POSTGRES_URL is not set", "no graph database: set NEO4J_URI")
    assert ci_checks.surprising_skips(fine) == []
    bad = results(tmp_path, "TEST_REDIS_URL not set: no Redis server to test against",
                  "needs samples/adventureworks.sqlite", "could not import &apos;moto&apos;")
    assert ci_checks.surprising_skips(bad) == ["t.n1: needs samples/adventureworks.sqlite",
                                               "t.n2: could not import 'moto'"]
    assert ci_checks.main(["skips", str(bad)]) == 1


# --- ci.yml ---------------------------------------------------------------------------------------

def test_a_change_to_documents_alone_runs_the_lint_job_only() -> None:
    for name, job in JOBS.items():
        if name in ALWAYS:
            assert "if" not in job and "needs" not in job, name
        else:
            assert job["needs"] == "changes" and job["if"] == "needs.changes.outputs.product == 'true'", name
    (question,) = [line for line in runs("changes").splitlines() if "ci_checks.py changed" in line]
    assert "|" not in question        # a script that fails behind a pipe would skip every job: green
    for check in ("ruff check .", "code_map.py", "agentic_reporting.core.release_record --check"):
        assert check in runs("lint"), check


def test_the_full_suite_runs_once_and_nothing_in_it_may_skip_quietly() -> None:
    whole = [name for name in JOBS if re.search(r"^pytest(?! .*tests/)", runs(name), re.MULTILINE)]
    assert whole == ["test"] and "strategy" not in JOBS["test"]
    assert "python infra/ci_checks.py skips" in runs("test") and "load_adventureworks.py" in runs("test")


def test_the_other_jobs_run_a_test_file_only_against_a_real_server() -> None:
    with_tests = {name for name in JOBS if name != "test" and "pytest" in runs(name)}
    assert with_tests == {"stores", "graphdb"} == {name for name in JOBS if "services" in JOBS[name]}


def test_every_offline_eval_still_has_its_job() -> None:
    everything = "\n".join(map(runs, JOBS))
    for name in ("report_eval", "schema_linking_eval", "chat_eval", "sales_gold_eval", "rag_eval",
                 "forecast_chat_eval", "investigate_eval", "long_investigation_eval", "demand_agent_eval",
                 "release_gate", "redteam_eval", "document_screen_eval", "cypher_eval", "parser_bench",
                 "ingest_eval"):
        assert f"python -m eval.{name}" in everything, name
