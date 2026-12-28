# Plan: the demand agent on AgentCore Runtime, a trial

**Goal.** Know, from a measured run, whether the demand agent should move from Lambda to Amazon Bedrock AgentCore Runtime.

## Changes
| File | What |
|---|---|
| `demand_agent/agentcore.py` | The agent as one web server on port 9000: front door and worker in one container, and `/ping` |
| `demand_agent/app.py`, `card.py`, `door.py`, `config.py`, `lambda_front.py` | Small openings: the card's address and bindings can be given, the worker function is optional |
| `infra/agentcore_trial/` | A Terraform root of its own: sign-in pool, task table, the image, and both runtimes side by side |
| `eval/agentcore_trial.py` | The same reviews on both: verdicts, sign-in rules, time and cost |
| `docs/adr/0051-demand-agent-stays-on-lambda.md` | The decision, written after the run |

## Reuse
The whole agent: app, door, executor, task store, worker. The image is dev's pipeline image plus this code.

## Why a Terraform root of its own
The product pins the AWS provider at 5.x, which has no AgentCore. The trial uses 6.x. It is made, measured and destroyed, as
`infra/service_evidence` was. It reads dev's data files and changes nothing of dev.

## Proof
- Offline: `pytest tests/test_demand_agentcore.py`, `terraform validate`.
- On AWS: `python -m eval.agentcore_trial`. Same verdict for every review on both; every sign-in rule holds on both.

## What decides
AgentCore wins only if all verdicts and sign-in rules are the same, **and** it brings something Lambda does not, at a cost we
accept. Otherwise the agent stays on Lambda.

## Out of scope
Dev and prod, the sales assistant's client (it uses the HTTP+JSON binding, which AgentCore does not serve), AgentCore's
gateway, memory and identity services.

## Cost and way back
Under $1. `terraform destroy` removes everything.

## Record (28 Dec 2026)
- **What changed.** The agent can run as one container on AgentCore Runtime. It stays on Lambda.
- **Why.** Same decisions in 6 of 6 reviews and all 9 rules kept, but slower to answer, and our refusal reasons are lost.
- **Proof.** `eval/results/agentcore_trial_2026-12-28.json`, [ADR-0051](../adr/0051-demand-agent-stays-on-lambda.md).
