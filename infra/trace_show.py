"""Print one trace as a tree, from the span lines in the functions' log groups (ADR-0037).

    python infra/trace_show.py aref-dev <trace id>                 # the last 6 hours
    python infra/trace_show.py aref-dev <trace id> --hours 48
    python infra/trace_show.py aref-dev last                       # the newest answer's trace
    python infra/trace_show.py --file spans.jsonl [<trace id>]     # lines saved from a local run

With ``AR_TRACE_EXPORT=log`` every span is one JSON line (``"event": "span"``) in the log group
of the function that made it. One trace can cross four functions: the service or the stream,
then the demand agent's front door and its worker. This script asks CloudWatch Logs Insights
for the lines of one trace id across those groups and prints them as one tree, with the time,
the tokens and the cost of each step.

Needs boto3 and credentials that may run a Logs Insights query on the groups (for example
``AWS_PROFILE=agentic``); ``--file`` needs neither. It reads logs and changes nothing. A query
is billed by the data it scans: a few megabytes here.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

FUNCTIONS = ("service", "agui", "chat", "report", "demand", "demand-worker")
TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
QUERY = 'fields @message | filter event = "span" and trace_id = "{trace}" | limit 5000'
# The metrics line of each answer names its trace: the newest one is "the last answer".
LAST = ('fields @message | filter event = "answer_metrics" and ispresent(trace_id) '
        '| sort @timestamp desc | limit 1')


def spans_of(lines: list[str], trace: str | None = None) -> list[dict[str, Any]]:
    """The span lines among ``lines`` (anything else is skipped), for one trace if named."""
    out = []
    for raw in lines:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("event") == "span" and (trace is None or rec.get("trace_id") == trace):
            out.append(rec)
    return out


def _detail(span: dict[str, Any], parent_service: str | None) -> str:
    a = span.get("attributes") or {}
    bits = [f"{span.get('ms', 0):,.0f} ms"]
    if span.get("service") != parent_service:
        bits.append(f"[{span.get('service')}]")           # the trace crossed to another function
    if span.get("kind") not in (None, "INTERNAL"):
        bits.append(str(span["kind"]).lower())
    if "gen_ai.usage.input_tokens" in a:
        bits.append(f"{a['gen_ai.usage.input_tokens']} in / {a.get('gen_ai.usage.output_tokens', 0)} out")
    if a.get("aref.cost_usd"):
        bits.append(f"${a['aref.cost_usd']:.6f}")
    for key in ("aref.schema", "aref.task", "aref.status", "aref.model", "aref.verdict",
                "aref.answer_mode", "aref.plan_source"):
        if a.get(key) not in (None, ""):
            bits.append(f"{key[5:]}={a[key]}")
    if span.get("status") == "ERROR":
        bits.append(f"ERROR: {span.get('status_message', '')[:80]}")
    return "  ".join(bits)


def tree(spans: list[dict[str, Any]]) -> str:
    """The spans of ONE trace as an indented tree, children in start order, then the totals."""
    if not spans:
        return "no spans"
    by_id = {s["span_id"]: s for s in spans}
    kids: dict[str | None, list[dict[str, Any]]] = {}
    for s in spans:
        parent = s.get("parent_span_id")
        kids.setdefault(parent if parent in by_id else None, []).append(s)
    for group in kids.values():
        group.sort(key=lambda s: s.get("start_ns", 0))
    out: list[str] = []

    def walk(span: dict[str, Any], depth: int, parent_service: str | None) -> None:
        out.append(f"{'  ' * depth}{span['name']}   {_detail(span, parent_service)}")
        for child in kids.get(span["span_id"], []):
            walk(child, depth + 1, span.get("service"))

    for root in kids.get(None, []):
        walk(root, 0, None)
    calls = [s for s in spans if (s.get("attributes") or {}).get("gen_ai.operation.name") == "chat"]
    tokens_in = sum((s["attributes"].get("gen_ai.usage.input_tokens") or 0) for s in calls)
    tokens_out = sum((s["attributes"].get("gen_ai.usage.output_tokens") or 0) for s in calls)
    cost = sum((s["attributes"].get("aref.cost_usd") or 0.0) for s in calls)
    services = sorted({str(s.get("service")) for s in spans})
    errors = sum(1 for s in spans if s.get("status") == "ERROR")
    out.append("")
    out.append(f"{len(spans)} spans, {len(services)} function(s): {', '.join(services)}")
    out.append(f"{len(calls)} model calls, {tokens_in} tokens in, {tokens_out} out, ${cost:.6f}"
               + (f", {errors} span(s) in error" if errors else ""))
    return "\n".join(out)


def _query(logs: Any, groups: list[str], query: str, hours: float) -> list[str]:
    """Run one Logs Insights query to its end; returns the ``@message`` of each row."""
    now = int(time.time())
    q = logs.start_query(logGroupNames=groups, startTime=now - int(hours * 3600),
                         endTime=now + 60, queryString=query, limit=5000)
    while True:
        res = logs.get_query_results(queryId=q["queryId"])
        if res["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            break
        time.sleep(1)
    if res["status"] != "Complete":
        raise SystemExit(f"the log query ended as {res['status']}")
    return [f["value"] for row in res["results"] for f in row if f["field"] == "@message"]


def last_trace(messages: list[str]) -> str | None:
    """The trace id on the newest answer's metrics line (``messages``: newest first)."""
    for raw in messages:
        try:
            trace = json.loads(raw).get("trace_id")
        except ValueError:
            continue
        if isinstance(trace, str) and TRACE_ID.fullmatch(trace):
            return trace
    return None


def fetch(env: str, trace: str, hours: float, region: str | None = None) -> list[dict[str, Any]]:
    """The span lines of ``trace`` (or of the newest answer, for ``last``) from the log groups
    of ``env`` (Logs Insights)."""
    import boto3
    logs = boto3.client("logs", region_name=region)
    wanted = {f"/aws/lambda/{env}-{f}" for f in FUNCTIONS}
    found = []
    for page in logs.get_paginator("describe_log_groups").paginate(
            logGroupNamePrefix=f"/aws/lambda/{env}-"):
        found += [g["logGroupName"] for g in page["logGroups"] if g["logGroupName"] in wanted]
    if not found:
        raise SystemExit(f"no log group /aws/lambda/{env}-* found in this account and region")
    groups = sorted(found)
    if trace == "last":
        newest = last_trace(_query(logs, groups, LAST, hours))
        if newest is None:
            raise SystemExit(f"no answer with a trace in the last {hours:g} hours")
        trace = newest
        print(f"trace {trace}\n")
    return spans_of(_query(logs, groups, QUERY.format(trace=trace), hours), trace)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("target", nargs="?", help="the environment's name (aref-dev, aref-prod), "
                                              "or with --file the trace id")
    ap.add_argument("trace", nargs="?", help="the trace id: 32 hex characters, or 'last'")
    ap.add_argument("--file", help="read span lines from this file instead of CloudWatch")
    ap.add_argument("--hours", type=float, default=6.0, help="how far back to look (default 6)")
    ap.add_argument("--region", default=None)
    args = ap.parse_args(argv)
    if args.file:
        trace = args.trace or args.target
        spans = spans_of(Path(args.file).read_text(encoding="utf-8").splitlines(), trace)
        if trace is None and len({s["trace_id"] for s in spans}) > 1:
            ids = sorted({s["trace_id"] for s in spans})
            print("the file holds several traces; name one:\n  " + "\n  ".join(ids), file=sys.stderr)
            return 2
    else:
        if not args.target or not args.trace or not (
                args.trace == "last" or TRACE_ID.fullmatch(args.trace)):
            ap.error("give the environment's name and a trace id of 32 hex characters, or 'last'")
        if not re.fullmatch(r"aref-[a-z0-9-]{1,20}", args.target):
            ap.error("the environment's name looks like aref-dev")
        spans = fetch(args.target, args.trace, args.hours, args.region)
    print(tree(spans))
    return 0 if spans else 1


if __name__ == "__main__":
    raise SystemExit(main())
