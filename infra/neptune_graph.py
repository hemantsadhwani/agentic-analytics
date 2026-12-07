"""The knowledge graph's Neptune graph session: make sure it exists, print its id (ADR-0030).

    python infra/neptune_graph.py ensure --name aref-dev-kg     # prints the graph id (g-...)
    python infra/neptune_graph.py show   --name aref-dev-kg     # status, size, id; exit 1 if none
    python infra/neptune_graph.py delete --name aref-dev-kg     # only when asked (destroy)

**Why a script and not Terraform.** A *graph session* (``computeConfiguration.graphSession``:
compute that stops when idle and starts on the next query) is new in the Neptune Analytics API.
Neither the Terraform AWS provider (``aws_neptunegraph_graph`` has only ``provisioned_memory``,
checked 7 Dec 2026) nor CloudFormation can create one yet. So this script owns the graph's
lifecycle, idempotently, by name; Terraform gets the id as ``var.kg_graph_id`` and owns only
the IAM that may query it. When the provider supports sessions, the graph moves into Terraform
with an ``import`` block (same name, same id).

**What it creates.** ``minMemory`` 4 s-NCU (the smallest; bursts to 8), no replicas, a public
endpoint (every call is signed with IAM; the chat Lambda is not in a VPC), deletion protection
on, the stack's tags (``project=agentic-ref``, ``env``, ``managed_by``), applied again on every
run. The deploy role may create, change or delete only a graph tagged ``project=agentic-ref``.
An idle graph costs its storage only, about $0.26 a month in ap-south-1; running, $0.071 per
s-NCU-hour (7 Dec 2026 price list).

Needs boto3 1.44.19 or newer (the first with ``computeConfiguration``); credentials from the
standard chain (the deploy role in CI, ``AWS_PROFILE=agentic`` locally).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any

MIN_MEMORY = 4
TAGS = {"project": "agentic-ref", "managed_by": "infra/neptune_graph.py"}
WAIT_S = 900


def client() -> Any:
    import boto3

    c = boto3.client("neptune-graph", region_name=os.environ.get("AWS_REGION", "ap-south-1"))
    if "GraphSessionConfiguration" not in c.meta.service_model.shape_names:
        raise SystemExit("this boto3 cannot create a graph session: pip install 'boto3>=1.44.19'")
    return c


def find(c: Any, name: str) -> dict[str, Any] | None:
    for page in c.get_paginator("list_graphs").paginate():
        for g in page.get("graphs", []):
            if g["name"] == name:
                return c.get_graph(graphIdentifier=g["id"])
    return None


def wait(c: Any, graph_id: str) -> dict[str, Any]:
    t0 = time.time()
    while True:
        g = c.get_graph(graphIdentifier=graph_id)
        if g["status"] not in ("CREATING", "UPDATING", "RESETTING", "SNAPSHOTTING", "IMPORTING"):
            return g
        if time.time() - t0 > WAIT_S:
            raise SystemExit(f"{graph_id} still {g['status']} after {WAIT_S} s")
        time.sleep(10)


def ensure(c: Any, name: str, env: str) -> dict[str, Any]:
    g = find(c, name)
    if g is None:
        print(f"creating graph session {name}", file=sys.stderr)
        g = c.create_graph(graphName=name, publicConnectivity=True, replicaCount=0,
                           deletionProtection=True,
                           computeConfiguration={"graphSession": {"minMemory": MIN_MEMORY}},
                           tags={**TAGS, "env": env})
    g = wait(c, g["id"])
    c.tag_resource(resourceArn=g["arn"], tags={**TAGS, "env": env})
    if g["status"] == "FAILED":
        raise SystemExit(f"{name} ({g['id']}) is FAILED: {g.get('statusReason')}")
    session = (g.get("computeConfiguration") or {}).get("graphSession")
    if not session:
        raise SystemExit(f"{name} ({g['id']}) exists but is not a graph session; refusing to use it "
                         "(a provisioned graph bills every hour)")
    return g


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("action", choices=["ensure", "show", "delete"])
    ap.add_argument("--name", required=True, help="graph name, e.g. aref-dev-kg")
    args = ap.parse_args(argv)
    if not args.name.startswith(("aref-dev-", "aref-prod-")):
        raise SystemExit("graph names start with aref-dev- or aref-prod-")
    env = args.name.split("-")[1]
    c = client()
    if args.action == "ensure":
        print(ensure(c, args.name, env)["id"])
        return 0
    g = find(c, args.name)
    if g is None:
        print(f"no graph named {args.name}", file=sys.stderr)
        return 1
    if args.action == "show":
        print({k: g.get(k) for k in ("id", "status", "computeConfiguration", "replicaCount",
                                       "deletionProtection", "endpoint")})
        return 0
    if g.get("deletionProtection"):
        c.update_graph(graphIdentifier=g["id"], deletionProtection=False)
        wait(c, g["id"])
    c.delete_graph(graphIdentifier=g["id"], skipSnapshot=True)
    print(f"deleting {args.name} ({g['id']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
