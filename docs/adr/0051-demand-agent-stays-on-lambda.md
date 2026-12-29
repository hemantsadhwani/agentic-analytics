# 51. Should the demand agent move from Lambda to AgentCore Runtime?

**Status:** chosen 28 Dec 2026, after a run of the same agent on both. The agent stays on Lambda.

> The trial's code was removed (`demand_agent/agentcore.py`, `eval/agentcore_trial.py`, `infra/agentcore_trial/`).
> The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

**In one line:** AgentCore Runtime ran our agent correctly, but it gave us nothing we lack and hid our reasons for saying no.

## The problem
Amazon Bedrock AgentCore Runtime is AWS's own place to host agents, and it speaks A2A. Our demand agent speaks A2A too,
and runs on two Lambda functions. Did we build something that AWS now gives us?

## What we chose

```mermaid
flowchart LR
    T[One test, two tokens] --> A[AgentCore Runtime: one container]
    T --> L[Lambda: front door and worker]
    A --> S{Same decisions, same rules kept?}
    L --> S
    S -- yes, on both --> B{Does AgentCore bring something more?}
    B -- no --> K[Stay on Lambda]
```

- **The agent stays on Lambda.** Both places gave the same decision in 6 of 6 reviews.
- **The same code ran on both.** `demand_agent/agentcore.py` was the same agent as one web server.
- **We look again when a review needs more than 15 minutes.** That is Lambda's limit. AgentCore allows 8 hours.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Move the agent to AgentCore | Slower to answer, our refusal reasons are lost, and nobody can read the agent's card without a token |
| Decide from the documents | They do not say that a refusal arrives as "424, runtime error". The run showed it |
| Run it on both for good | Two places to watch and patch, for one agent |

## What it cannot do yet
- The trial had 8 reviews on each side. It says nothing about heavy load.
- AgentCore's memory, gateway and identity services were not tried.

## Try it
```
python -m eval.agentcore_trial --trial trial.json --reviews 6
```

## In short
> "I ran the same agent on AgentCore Runtime and on Lambda, side by side. The decisions were the same and every sign-in rule
> held. But AgentCore answered in 2.3 seconds against 0.2, and it turned our clear refusals into a general error. The one thing
> it does better is long work, up to 8 hours, and our review takes half a minute. So it stays on Lambda, and I know what would
> change my mind."

## New words
| Word | Meaning |
|---|---|
| AgentCore Runtime | An AWS service that runs an agent's container, one small private computer for each conversation |
| A2A | An open protocol for one agent to ask another agent for work |
| agent card | A small public page where an agent says what it can do and how to call it |
| session | One conversation. On AgentCore, each session starts a small computer of its own |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The rule, written before the run** ([plan](../plans/2026-12-28-agentcore-trial.md)): AgentCore wins only if all decisions and
sign-in rules are the same, **and** it brings something Lambda does not, at a cost we accept.

**The run, 28 Dec 2026, Mumbai.** The same image and data files on both; a task table each; tokens from a real Cognito pool.
Raw results: `eval/results/agentcore_trial_2026-12-28.json`.

| | AgentCore Runtime (V2) | Lambda |
|---|---|---|
| Same decision (verdict, best model, reasons) | 6 of 6 | 6 of 6 |
| Same in every figure | 5 of 6: one model's bias was -0.3% on one side and -0.2% on the other | |
| Reviews that failed | 0 | 0 |
| First answer, middle / slowest | 2.3 s / 2.6 s | 0.2 s / 1.3 s |
| Verdict ready, middle | 34 s | 24 s |
| Sign-in and sign-off rules kept | 9 of 9 | 9 of 9 |
| The caller learns our reason for a refusal | in none of 8 | in 8 of 8 |
| Card readable without a token | no (401) | yes |
| A2A bindings a caller can use | JSON-RPC only | JSON-RPC and HTTP+JSON |
| Longest work | 8 hours | 15 minutes |
| Compute for one review | $0.0033, from the metered use | $0.0011, from the billed time |

- **Why slower.** Each session starts a new computer, so each review pays the start. Lambda reuses a warm worker. The first two
  reviews of all, in a smaller run minutes before, took 78 seconds on both (`agentcore_trial_first_2026-12-28.json`).
- **Refusals.** A wrong or missing agent token is stopped by AgentCore itself, with 401 and its own words. The other five
  refusals are ours. The agent's log shows the right one each time (`no_user`, `missing_scope`, `four_eyes`, `not_a_planner`),
  but the caller gets `424 Runtime client error`. The usual way out is to answer 200 with an error inside.
- **Our own caller would have to change.** The sales assistant uses the HTTP+JSON binding. AgentCore passes on only
  `POST /` and the card.
- **Cost.** Lambda: 8 reviews, 216.6 billed seconds at 3,008 MB, $0.0000133334 for each GB-second. AgentCore: the
  same 8 reviews used 0.128 vCPU-hours and 0.614 GB-hours, by its own meter. Prices $0.1276 for each vCPU-hour and $0.0169 for
  each GB-hour. Neither charges for compute when idle.
- **What AgentCore needed.** An ARM container on port 9000 that answers `/ping`; `HealthyBusy` while a review runs, or the
  computer is stopped; the second token's header (`X-User-Authorization`) on an allow list; Terraform's AWS provider 6.
- **The stack** was `infra/agentcore_trial/`, a Terraform root of its own that read dev's files and changed nothing there. It was
  made, measured and destroyed.

</details>
