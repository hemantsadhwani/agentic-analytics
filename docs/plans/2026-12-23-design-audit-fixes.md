# Plan: what the design audit found, and the fixes

**Size:** risky (it changes who may read a document, a spend limit and the report gate)
**Date:** 2026-12-23
**Status:** approved by the owner on 23 Dec 2026 ("do items 1 to 5 on local branches"). Push, merge and prod each wait
for a separate yes.

## Goal
Every design claim in this repository is true in the code, and the faults found while checking are fixed.

## What was wrong, and what changed
| Found | Now |
|---|---|
| A publish that failed once left the report stuck: no longer paused, never published | The same decision, sent again, finishes it. The other decision is refused. The first person stays on the record |
| Two approvers at the same moment could both reach the gate | One request at a time: a conditional write |
| An upload run could overwrite the index of a run that finished during its listing | The index's tag is read before the listing, so the older list loses and starts again |
| Past 200 runs, a new report could be missing from the list | Each run has a time item; the list reads the newest |
| No limit on what all signed-in users spend together | 500 questions and $1.00 a day, together, after the person's own limit |
| The chat never told the search which groups a person is in, so nobody could find a restricted document | The token's groups reach the search; a `finance` group exists |
| The signed-in chat looked for new uploads once per server copy | It looks on every question (S3 is still asked at most every five minutes) |
| A model call could hang for a minute, three times; `/api` lives 29 seconds | 12 seconds and two tries on `/api`, 25 on the stream, 45 in the report worker, 4 for the guardrail |
| A failed report raised no alarm: the worker catches its error and ends normally | It is counted, and an alarm reads the count and the function's errors |
| A run whose worker was stopped said "running" for ever | After 20 minutes the page shows it as failed |
| `postgresql://` as a checkpoint address was taken as a file name | It is refused, with the two addresses that work |

## Statements corrected
- Guide 11: moving to Snowflake or Postgres is a design, not built. The SQL, the time rules and the table lock are SQLite's.
- ADR-0020: the deployed service uses DynamoDB. No setting moves it to Postgres.
- ADR-0008: prod runs on Lambda, not Kubernetes; a fallback model on throttling is not built.
- `docs/compliance.md`: the hash chain is on the command line only; chat threads do not expire.
- ADR-0020, 0024, 0025, README, `demand_agent.md`: "never ran on real AWS" and "no table recovery" were out of date.

## Decisions
- **The shared limit comes after the person's own.** Else one person who keeps asking could use up everybody's day.
- **A stalled run is shown as failed, not written as failed.** AWS may still deliver the call, and the run then goes on.
- **Model time limits are per call.** They do not limit a whole answer, which may make several calls.
- **A group gives documents, never a role.** Roles stay the list in `identity.ROLES`.

## Proof
See "Record" below for the commands and results.

## Not now
- Snowflake or Postgres as the warehouse; Postgres checkpoints.
- A second model when the first is throttled.
- Moving traffic step by step with an automatic rollback; a web firewall.
- The budget alarm counts answers, while the cap counts model calls. The upload alarm does not see a run that hit its
  time limit. Both are known, neither is fixed here.
- An audit table the chat's own role cannot rewrite.

## Record
Run on a laptop on 23 Dec 2026, offline, no model call, no cost. CI has not run yet: nothing is pushed.

| Check | Result |
|---|---|
| Whole Python suite, in three parts | 2,509 passed, 110 skipped, 0 failed |
| Demand-agent, ingestion and retrieval tests again, with their extra packages | 1,092 passed, 5 skipped |
| `terraform test` in `infra/modules/app` | 47 passed |
| `eval` with `--fake`: report, schema linking, chat, documents, forecast chat, investigations, demand agent, ingestion, red team (88 cases) | each exits 0 |
| Code map check | passes; `web_api.py` and `session.py` got shorter |

**Not run yet:** anything on AWS. The time limits have not met a real slow model, and nobody has signed in as a member of
`finance`. Both are checked on dev after the merge.

**Cost:** one more alarm, two metrics, about $0.20 a month per environment.
