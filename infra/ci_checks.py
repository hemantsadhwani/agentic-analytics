"""Two questions CI answers in code, so they can be tested (``.github/workflows/ci.yml``).

    python infra/ci_checks.py changed --base <commit>   # product=false when only documents changed
    python infra/ci_checks.py skips tests.xml           # fails when a test skipped that should have run

``changed`` looks at every file between the base and HEAD. A prompt and a skill are Markdown too, and they are
the product: they count as code. When the base is not known, the answer is true and every job runs.

``skips`` reads pytest's own result file. The full suite runs in one job, so a package that is not installed
there would switch its tests off with no red mark. Only a test that needs a real server, or a file made
elsewhere, may skip.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Markdown in these folders is read by the product or by an eval. A README is a document anywhere.
PRODUCT_TEXT = ("agentic_reporting/", "demand_agent/", "skills/", "specs/", "eval/", "samples/")

# Files under docs/ that the product, a tool or a test opens.
READ_BY_CODE = re.compile(r"docs/(examples/aw_monthly_2013-11\.html|guide/agent_yaml_template\.yaml"
                          r"|data/sales_tables\.md|adr/(0026|0045)-.*\.md|runbooks/prod_and_deploys\.md)")

MAY_SKIP = re.compile("|".join([
    r"TEST_(POSTGRES|REDIS)_URL", r"(TEST_DYNAMODB|DEMAND_TEST)_TABLE", r"TEST_VECTOR_BUCKET",
    r"no graph database", r"reader data set not built",
    r"this platform's store differs"]))      # the forecasts' last digits depend on the machine


def is_document(path: str) -> bool:
    """True when no code, eval or test reads this file."""
    if READ_BY_CODE.fullmatch(path):
        return False
    if path.startswith("docs/") or path.rsplit("/", 1)[-1] == "README.md":
        return True
    return path.endswith(".md") and not path.startswith(PRODUCT_TEXT)


def product_changed(base: str, folder: Path = ROOT) -> bool:
    """True when a file that is not a document changed since ``base``, or when git does not know ``base``."""
    command = ["git", "diff", "--name-only", "--no-renames", f"{base}...HEAD"]
    if not base:
        return True
    diff = subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8")
    return diff.returncode != 0 or not all(is_document(path) for path in diff.stdout.splitlines())


def surprising_skips(results: Path) -> list[str]:
    """The tests that skipped for a reason CI does not expect, each with its reason."""
    found = []
    for case in ElementTree.parse(results).iter("testcase"):
        skipped = case.find("skipped")
        reason = "" if skipped is None else skipped.get("message", "")
        if skipped is not None and not MAY_SKIP.search(reason):
            found.append(f"{case.get('classname')}.{case.get('name')}: {reason}")
    return found


def main(argv: list[str] | None = None) -> int:
    """Answer one question. ``skips`` returns 1 when a test should have run."""
    parser = argparse.ArgumentParser(description="Two questions CI answers in code.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("changed").add_argument("--base", required=True)
    commands.add_parser("skips").add_argument("results", type=Path)
    arguments = parser.parse_args(argv)
    if arguments.command == "changed":
        print(f"product={str(product_changed(arguments.base)).lower()}")
        return 0
    surprising = surprising_skips(arguments.results)
    if surprising:
        print("\n".join(["These tests did not run, and nothing says they may skip:", *surprising]))
        return 1
    print("Every skipped test needs a server or a file that this job does not have.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
