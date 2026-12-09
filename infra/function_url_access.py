"""Give the AG-UI streaming function's URL the second permission Lambda now requires.

    python infra/function_url_access.py ensure --function aref-dev-agui   # add it if missing
    python infra/function_url_access.py check  --function aref-dev-agui   # change nothing

Why this is not in Terraform (ADR-0031, infra/modules/app/agui.tf): since October 2025 a new
Lambda function URL with AuthType NONE answers 403 unless the function's resource policy allows
BOTH ``lambda:InvokeFunctionUrl`` (Terraform adds it: ``aws_lambda_permission.agui_url``) and
``lambda:InvokeFunction`` limited to URL calls by the condition ``lambda:InvokedViaFunctionUrl``
(Lambda docs, "Control access to Lambda function URLs"). The pinned AWS provider (5.100.0) cannot
set that condition, and the statement without it would let any AWS account invoke the function
directly. So the deploy adds exactly that statement here, after the apply, idempotently.

``check`` fails when the URL statement or this one is missing, or when any statement lets
everyone invoke the function WITHOUT the URL-only condition. Needs boto3 1.44 or later (the
``InvokedViaFunctionUrl`` parameter); nothing else.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

SID = "FunctionURLInvokeAllowPublicAccess"   # the console's name for the same statement


def _statements(policy: dict[str, Any] | None) -> list[dict[str, Any]]:
    return list((policy or {}).get("Statement", []))


def _actions(st: dict[str, Any]) -> list[str]:
    a = st.get("Action", [])
    return [a] if isinstance(a, str) else list(a)


def _everyone(st: dict[str, Any]) -> bool:
    p = st.get("Principal")
    return p == "*" or (isinstance(p, dict) and p.get("AWS") == "*")


def _url_only(st: dict[str, Any]) -> bool:
    cond = st.get("Condition", {}).get("Bool", {})
    return str(cond.get("lambda:InvokedViaFunctionUrl", "")).lower() == "true"


def url_statement_present(policy: dict[str, Any] | None) -> bool:
    """Terraform's statement: anyone may call the URL of a NONE-auth function URL."""
    return any(st.get("Effect") == "Allow" and _everyone(st) and "lambda:InvokeFunctionUrl" in _actions(st)
               and st.get("Condition", {}).get("StringEquals", {}).get("lambda:FunctionUrlAuthType") == "NONE"
               for st in _statements(policy))


def invoke_statement_present(policy: dict[str, Any] | None) -> bool:
    """This script's statement: anyone may invoke, but only through the function URL."""
    return any(st.get("Effect") == "Allow" and _everyone(st) and "lambda:InvokeFunction" in _actions(st)
               and _url_only(st) for st in _statements(policy))


def open_invokes(policy: dict[str, Any] | None) -> list[str]:
    """Statements letting everyone invoke the function by ANY means: never wanted."""
    return [str(st.get("Sid", "?")) for st in _statements(policy)
            if st.get("Effect") == "Allow" and _everyone(st)
            and any(a in ("lambda:InvokeFunction", "lambda:*", "*") for a in _actions(st))
            and not _url_only(st)]


def read_policy(client: Any, function: str) -> dict[str, Any] | None:
    try:
        return json.loads(client.get_policy(FunctionName=function)["Policy"])
    except client.exceptions.ResourceNotFoundException:
        return None


def problems(policy: dict[str, Any] | None) -> list[str]:
    out = []
    if not url_statement_present(policy):
        out.append("no statement allows lambda:InvokeFunctionUrl for a NONE-auth URL "
                   "(Terraform's aws_lambda_permission.agui_url)")
    if not invoke_statement_present(policy):
        out.append("no statement allows lambda:InvokeFunction through the function URL only")
    for sid in open_invokes(policy):
        out.append(f"statement {sid} lets everyone invoke the function without the function URL")
    return out


def ensure(client: Any, function: str) -> list[str]:
    """Add the URL-only invoke statement when it is missing; return what is still wrong."""
    members = client.meta.service_model.operation_model("AddPermission").input_shape.members
    if "InvokedViaFunctionUrl" not in members:
        return ["this boto3 cannot set InvokedViaFunctionUrl: install boto3 1.44 or later"]
    policy = read_policy(client, function)
    if invoke_statement_present(policy):
        print(f"{function}: the URL-only invoke statement is already there")
    else:
        client.add_permission(FunctionName=function, StatementId=SID, Action="lambda:InvokeFunction",
                              Principal="*", InvokedViaFunctionUrl=True)
        print(f"{function}: added {SID} (lambda:InvokeFunction, only through the function URL)")
        policy = read_policy(client, function)
    return problems(policy)


def main(argv: list[str] | None = None, client: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["ensure", "check"])
    ap.add_argument("--function", required=True, help="e.g. aref-dev-agui (output agui_function)")
    ap.add_argument("--region", default="ap-south-1")
    args = ap.parse_args(argv)
    if client is None:
        import boto3
        client = boto3.client("lambda", region_name=args.region)
    if args.action == "ensure":
        bad = ensure(client, args.function)
    else:
        bad = problems(read_policy(client, args.function))
    for p in bad:
        print(f"  problem: {p}")
    if not bad:
        print(f"{args.function}: the function URL may be called, and only the URL may invoke it")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
