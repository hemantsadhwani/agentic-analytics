"""Read a Terraform plan and stop the deploy if it would delete or replace anything.

    terraform -chdir=infra/envs/dev plan -out=tfplan
    terraform -chdir=infra/envs/dev show -json tfplan > plan.json
    python infra/plan_guard.py plan.json                 # exit 1 if anything is deleted
    python infra/plan_guard.py plan.json --allow-destroy # destroy.yml only

Why: CI applies without a person reading the plan. A missing setting (an image tag, the
MLflow App's ARN) does not fail Terraform: it quietly plans to delete the resource that
setting switched on. A deleted pipeline Lambda or user pool is a real loss in prod. So every
deploy job reads its own plan first, and refuses any delete or replace (ADR-0026).

It prints the same counts as ``terraform plan`` ("Plan: 1 to add, 2 to change, 0 to
destroy"), the moves, and one line per resource that changes. Standard library only.

A ``removed`` block with ``destroy = false`` shows as the action ``forget``: Terraform stops
managing the object and leaves it in AWS (ADR-0031: the old site files left Terraform this way,
because the workflow uploads the site now). Nothing is deleted, so the guard lets it through and
lists each one, so a person reading the run sees exactly what left Terraform's care.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def summarise(plan: dict) -> dict[str, list[str]]:
    """Group the plan's resource changes: add, change, delete, replace, forget, moved."""
    out: dict[str, list[str]] = {"add": [], "change": [], "delete": [], "replace": [], "forget": [],
                                 "moved": [], "unknown": []}
    for rc in plan.get("resource_changes", []):
        addr = rc["address"]
        actions = rc.get("change", {}).get("actions", [])
        if rc.get("previous_address") and rc["previous_address"] != addr:
            out["moved"].append(f"{rc['previous_address']} -> {addr}")
        if actions in (["delete", "create"], ["create", "delete"]):
            out["replace"].append(addr)
        elif actions == ["create"]:
            out["add"].append(addr)
        elif actions == ["update"]:
            out["change"].append(addr)
        elif actions == ["delete"]:
            out["delete"].append(addr)
        elif actions == ["forget"]:      # removed { lifecycle { destroy = false } }: left in AWS
            out["forget"].append(addr)
        elif "delete" in actions:        # any other shape that deletes is treated as a delete
            out["delete"].append(addr)
        elif actions not in (["no-op"], ["read"], []):
            # A shape this guard does not know (for example forget-then-create): it stops the
            # run, so a new Terraform action is read by a person before it is ever applied.
            out["unknown"].append(f"{addr} {actions}")
    return out


def counts_line(s: dict[str, list[str]]) -> str:
    """The line ``terraform plan`` prints: a replace counts once as add and once as destroy."""
    add = len(s["add"]) + len(s["replace"])
    destroy = len(s["delete"]) + len(s["replace"])
    line = f"Plan: {add} to add, {len(s['change'])} to change, {destroy} to destroy"
    forget = len(s.get("forget", []))
    return line + (f", {forget} to forget." if forget else ".")


def report(s: dict[str, list[str]]) -> str:
    lines = [counts_line(s)]
    if s["moved"]:
        lines.append(f"Moved (no change): {len(s['moved'])}")
    if s.get("forget"):
        lines.append(f"Forgotten (left in AWS, no longer managed by Terraform): {len(s['forget'])}")
    for kind in ("add", "change", "replace", "delete", "forget", "unknown", "moved"):
        for addr in s[kind]:
            lines.append(f"  {kind:8} {addr}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plan_json", type=Path, help="output of: terraform show -json <planfile>")
    ap.add_argument("--allow-destroy", action="store_true",
                    help="let deletes and replaces through (destroy.yml only)")
    ap.add_argument("--summary", type=Path, default=None,
                    help="also append the report to this file (GitHub's $GITHUB_STEP_SUMMARY)")
    args = ap.parse_args(argv)
    plan = json.loads(args.plan_json.read_text(encoding="utf-8"))
    s = summarise(plan)
    text = report(s)
    print(text)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as f:
            f.write("```\n" + text + "\n```\n")
    if s["unknown"] and not args.allow_destroy:
        print(f"\nSTOP: {len(s['unknown'])} resource(s) have an action this guard does not know. "
              "Nothing was applied.\nRead the plan, then teach infra/plan_guard.py the action.")
        return 1
    lost = s["delete"] + s["replace"]
    if lost and not args.allow_destroy:
        print(f"\nSTOP: this plan deletes or replaces {len(lost)} resource(s). Nothing was applied.\n"
              "Usual cause: a setting missing from this run (an image tag, the MLflow App ARN).\n"
              "If the delete is intended, apply it by hand after reading the plan "
              "(docs/runbooks/prod_and_deploys.md).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
