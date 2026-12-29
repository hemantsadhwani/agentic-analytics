# 54. How do the agents talk to each other?

**Status:** Decided 29 Dec 2026. Typed state, MCP (to the forecast store) and A2A run in the product today. The tower's use of all three and the tickets server are on dev and live on prod since 29 Dec 2026. Cases ran on both on real models ([dev](../runbooks/first_deploy_of_the_tower.md#record), [prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)). The function that writes the nightly file for the improvement team is on both too; its export has not been seen to run.

**In one line:** Typed state inside a team, MCP to a tool, A2A only to another team's agent, and files for the improvement team.

## The problem
The control tower ([ADR-0053](0053-sales-control-tower.md)) brings more agents and more hand-offs.
A protocol between every pair would look tidy. It would also add sign-in, time and failure at each hop.
Without a rule, each new agent would pick its own way.

## What we chose

```mermaid
flowchart LR
    subgraph T[The tower's team]
        P[Planner] <-->|typed state| S[Four specialists]
        S -->|typed state| A[Action step]
    end
    A -->|MCP| K[Tickets]
    S -->|MCP| F[Forecast store]
    T -->|A2A| D[Demand agent: another team]
    T -->|files| I[Improvement team]
```

- **Inside a team: typed objects in one process.** One owner, one deployment.
- **To a tool: MCP.** One call, one result, no judgement.
- **To another team's agent: A2A.** That team has its own data, its own rules and its own person who signs.
- **To the improvement team: files.** It works later and must hold no run-time rights.
- **So there is one A2A link, on purpose.** The action step is part of the team, so it is no A2A agent.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A2A between all agents | A network call and a sign-in at each hop, between parts that ship together |
| The ticket system as an agent | It makes no judgement. It opens a ticket and gives back a number |
| MCP to the demand agent | A tool answers at once. A review takes half a minute, may be refused, and may wait for its own person |
| A live connection to the improvement team | What reads users' traces must not be able to call the product |

## What it cannot do yet
- **The tower asks as itself.** No person is signed in when a case opens, so its request carries a scope of its own ([ADR-0036](0036-demand-planning-agent-over-a2a.md), amended). It works on dev and on prod.
- Both teams run in one AWS account. The border between them is sign-in, not the account.

## Try it
```
python -m eval.demand_agent_eval --fake
```
The A2A link as it is today, offline.

## In short
> I ask who owns the other side. The same team: a typed object. A tool: MCP. Another team's agent: A2A. That gives one A2A link, and I can say why it is there. A protocol between my own specialists would cost time and give nothing.

## New words
| Word | Meaning |
|---|---|
| typed state | A record with fixed fields that the steps of one workflow share |
| MCP | An open protocol for calling a tool: one call, one result |
| A2A | An open protocol for giving a job to another agent, which may take time or say no |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**One rule, four answers.** [ADR-0045](0045-which-agent-pattern-for-which-job.md) says when a capability becomes a step, a tool, a specialist or a separate agent. This page says how each one is reached.

**Why specialists at all.** The same 16 development questions, three times each ([evidence](../evidence/multi_agent_value.md)):

| Design | Right, of 48 | Mean cost of an answer |
|---|---|---|
| One agent with every tool | 35 | $0.0204 |
| A planner and four specialists, first run | 47 | $0.0073 |
| The same, with code's own standard splits | 48 | $0.0084 |
| A fixed plan, no planner | 48 | $0.0019 |

The third row was measured on the questions its change came from, so it is no fresh test.

**What the A2A link costs.** A review takes 23.9 seconds in the middle case, almost all of it the re-test of the models ([evidence](../evidence/a2a_demand_agent.md), section 5).

**What crosses each border.** Tower to demand agent: a series and a month, no figure and no free text. Tower to tickets: the six fields of `open_ticket` ([ADR-0055](0055-one-action-behind-an-approval.md)). Product to improvement team: the feedback file, traces and typed diagnoses. Back: a pull request.

</details>
