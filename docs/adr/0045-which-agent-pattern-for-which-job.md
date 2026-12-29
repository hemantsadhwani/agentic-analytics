# 45. Which agent pattern for which job

**Status:** decided 27 Dec 2026 (Hemant). It names the patterns the product already runs and sets the rule for the next job. It changes no code.

**In one line:** Each job gets the simplest established pattern that passes its test: a workflow where the path is known, plan-and-execute where the work splits, a capped ReAct loop inside one specialist, and a separate agent over A2A where another team owns the job.

## The problem
An agent loop is easy to add and costly to run. Each step up in freedom costs more, runs slower and is harder to test.
Without a rule, every new job becomes "one more agent". Then cost grows, mistakes spread from step to step, and nobody can say why a design was chosen.
The product already runs four different patterns. Until now no page named them, or said when to use which.

## What we chose

```mermaid
flowchart TD
    Q[A new job for the assistant] --> O{Own owner, own data, and others can reuse it?}
    O -- yes --> S[A separate agent, reached over A2A]
    O -- no --> A{Is the path known before it runs?}
    A -- yes --> W[Workflow: route, prompt chain, parallel steps]
    A -- no --> B{Does it split into independent tasks?}
    B -- yes --> P[Plan-and-execute: a planner and parallel specialists]
    B -- no --> R[ReAct loop inside one specialist, with a cap]
```

- **Start at the simplest pattern.** Climb only when a measurement pays for the step.
- **Chat and reports are workflows.** Code fixes their path; a model works inside some steps.
- **"Why did it change?" is a parallel workflow that climbs to plan-and-execute when it must.** Code measures every split. A planner plans the second round only when no part stands out.
- **ReAct runs only inside the sales specialist**, in the planner's round, capped at two turns: pick the splits, read the results, pick the drill-downs.
- **Every pattern ends in a code check with one repair.** The checker is code, because a number has one right answer.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| One ReAct agent holding every tool | Measured (ADR-0035): 35 right of 48 against 48, at 2.4 times the cost. Its one context grows every turn. |
| A planner in front of every question | Chat's path is known before it runs. A planner there adds model calls and nothing to test against. |
| A supervisor that hands off from agent to agent | Hand-offs run in series and add a model call for each hop. Our tasks are independent, so they fan out. |
| A model as the checker | A model gives an opinion; code gives a proof. Every number here can be matched to a row. |
| A2A between the four specialists | One owner, one deployment, one trust boundary. A protocol there adds cost and no value (ADR-0036). |

## What it cannot do yet
- **The planner's own round is hardly tested.** It runs when no part stands out, about 4% of the changes in the sample data, and no question set covers those yet. On held-out harder questions code first got 21 of 21 and a planner on every question 15 of 21. [The numbers and their limits](../evidence/multi_agent_value.md).
- **The long investigation is new on prod** (since 29 Dec 2026, [ADR-0049](0049-long-investigations-and-past-cases.md)), and one job is on record there. It is the one job that needs a loop with its own stop rules, and code holds those rules.
- **The demand agent runs on Lambda.** Hosting it on AgentCore Runtime is a planned trial: not run yet.

## Try it
```
python -m eval.investigate_eval --split dev --arms BCDE --repeats 3
```
Arm B is the ReAct agent, C the planner on every question, D the fixed plan, E the product.

## In short
> I do not start with an agent. I start with the simplest pattern and climb only when a test pays for it. I measured three patterns on the same questions: one ReAct agent got 35 of 48 right, specialists under a planner got 48 at under half the cost, and a fixed plan also got 48 at a tenth of the cost. Then I found questions the fixed plan could not answer. The planner got 15 of 21, and code that measures every split got all 21. So code goes first, the planner steps in when no part stands out, and a job another team owns is a separate agent over A2A.

## New words
| Word | Meaning |
|---|---|
| workflow | A path of steps that code decides |
| agent | A loop where the model decides the next step |
| prompt chain | Fixed steps in order, each one a model call or a code step |
| plan-and-execute | A model writes a plan first; workers then carry it out |
| ReAct | Reason and act: one model thinks, calls a tool, reads the result, and repeats |
| evaluator | A checker that sends bad work back for one repair |
| A2A | A standard way for one agent to give a job to another agent |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The ladder, cheapest first.** The workflow names are those of Anthropic's guide "Building effective agents" (2024). ReAct is from the paper "ReAct: Synergizing Reasoning and Acting in Language Models" (2022).

| Step | Pattern | What it is | Where the product uses it |
|---|---|---|---|
| 1 | Code or a template | No model call | Routing; an answer that is one number (`agents/sales_chat/chat/code_sentences.py`) |
| 2 | Routing and a prompt chain | Fixed steps, a model inside some | Chat (`agents/sales_chat/chat/`); reports, one section per step (`agents/report/graph/`) |
| 3 | Parallel workflow | A fixed plan; independent steps at the same time | Every investigation starts here: all splits, the forecast check, the documents (`agents/investigation/code_first.py`) |
| 4 | Evaluator and repair | A checker sends bad work back, once | Every flow (`check.py`, `agents/investigation/checker.py`, `demand_agent/note.py`) |
| 5 | Plan-and-execute | A model writes the plan; workers run it; one more round | The investigation team, when no part stands out (`agents/investigation/planner/`) |
| 6 | ReAct | One model loops: think, act, read the result | Capped at two turns in the sales specialist (`agents/investigation/agents/sales_analyst.py`); uncapped only as the eval's control (`eval/investigate_single_agent.py`) |
| 7 | Autonomous agent | It loops until its own stop rule | Not built |

**The four parts of the product.**

| Part | Pattern | Why this one |
|---|---|---|
| Chat ("sales agent") | Workflow: routing, then a prompt chain; code checker, one repair | The path is known. Code routes it and tests can cover it. |
| Investigation team | A parallel workflow first, plan-and-execute when no part stands out; at most 2 rounds, 6 tasks a round, 16 model calls, $0.02, 75 seconds | The sub-questions are independent, and each specialist sees only its own tools. |
| Report ("report agent") | Workflow: a prompt chain, one section per step; code checker, one repair; a person approves | The sections are known before the run starts. |
| Demand agent | A separate agent over A2A; inside it, a fixed pipeline where code gives the verdict and a model writes only the note | Another team owns forecasts. It has its own data and sign-in, and any agent that reads its card can call it (ADR-0036). |

The product's names stay "sales agent" and "report agent". In strict terms both are workflows, because code fixes the path.

**Measured, same 16 development questions, three runs each, same model** (ADR-0035; `eval/results/investigate_eval_2026-12-15.json` for the ReAct agent, `investigate_eval_2026-12-16_arms_cd_dev_3ed2117.json` for the other two):

| Pattern | Right, of 48 | Cost per answer | Input tokens | Model calls | Time, p50 |
|---|---|---|---|---|---|
| ReAct: one agent with all four tools | 35 | $0.0204 | 27,464 | 8.0 | 7.5 s |
| Plan-and-execute with four specialists (the product until 27 Dec) | 48 | $0.0084 | 11,901 | 9.8 | 7.7 s |
| Parallel workflow: the fixed plan, no planner | 48 | $0.0019 | 4,285 | 4.0 | 3.4 s |

This is the development set, not a sealed test. On the 8 held-out questions, run once before the last change, the three were right in 14, 18 and 18 of 24 answers.

**When to climb a step.** Only when a registered measurement shows the simpler pattern fails and the next one passes, on questions the simpler pattern was not tuned on.

**A new capability: inside, a tool, or a separate agent.**

| The capability | It becomes | Example here |
|---|---|---|
| Is tied to one agent's own context | A step inside that agent | Ranking passages, inside the documents specialist |
| Is one call with one result, and no judgement | A tool, over MCP | The forecast tools (ADR-0012) |
| Is independent, with the same owner and the same data rights | A specialist in the team, in the same deployment | The four specialists (ADR-0035) |
| Has its own owner and its own data, runs long, and others can reuse it | A separate agent, over A2A | The demand agent (ADR-0036) |

</details>
