# 57. Which prompt gave this answer?

**Status:** Decided and built 29 Dec 2026. On dev and live on prod since 29 Dec 2026. The release gate first ran twice on the real models by hand: it refused one release and passed the next ([the record](../runbooks/first_deploy_of_the_tower.md#record)). The same day it ran inside a promote and passed ([the record](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**In one line:** Every prompt is a file with a hash, every agent has one page of facts, every release has a record, and no release reaches prod before the real models passed a fixed set of questions.

## The problem
A change of one line in a prompt can change every answer. Many prompts sat inside Python files.
A trace showed the model of a call, but not which prompt text it was given.
CI tests with a fake model. So a prompt that the real model misreads can pass every test.

## What we chose

```mermaid
flowchart LR
    P[Prompt file and its hash] --> T[On a text model call's trace]
    P --> R[Release record: prompts, models, scores by agent]
    Y[agent.yaml] --> R
    R --> G{Release gate: 36 questions, real models}
    G -- at or above the marks --> O[Prod]
    G -- below --> X[Refused]
```

- **Prompts are files,** one folder for each agent. One loader gives the text and its hash.
- **Each agent has an `agent.yaml`:** job, owner, pattern, models, prompts, tools, limits, tests, and who it talks to. It shows a limit in dollars only where code stops a run at it.
- **The release record grows.** `release.json` also names each agent's prompt hashes, models and scores. CI fails when it is out of date.
- **A gate on the real models** stands before every promote to prod. The questions grow from failures.
- **Recorded replies make a repeat free.** A real reply is kept once. The same call later reads it back.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A prompt store outside the repo | A prompt could change without a review, a test or a release |
| Version numbers written by hand | People forget them. A hash cannot be forgotten |
| Gate with a cheaper model | It says nothing about the model that prod runs |
| Real models on every push | It costs money each time and would fail on a slow reply |

## What it cannot do yet
- **Inside a promote, the gate has only said yes.** It has run there on one release. Its one refusal was by hand (29 Dec 2026): four agents passed, the action agent scored 6 of 7, and the release was refused. After the prompt was changed, all five passed. In a promote it needs a right of its own for the deploy role (`infra/bootstrap/release_gate_policy.json.tftpl`, applied on 29 Dec 2026). Its document questions search dev's document index, which the promote workflow names and the role may read already.
- It does not ask the graph database, the fine-tuned question reader or the picture prompts.
- **Not every model call has a stamp.** Text model calls carry the agent, the prompt's name and hash, and the release. Three kinds carry none: screening a document, reading pictures and scans, and embeddings (text turned into numbers for search). The Agents page lists them.
- Recorded replies cover text calls to a model. Embeddings and picture reading are still paid each time.
- 36 questions catch a broken prompt, not a small loss of quality.
- A recorded reply shows what the model said then. The gate must ask it again when a prompt or a model changes.

## Try it
```
python -m eval.release_gate --fake                       # every question, offline models, $0
python -m agentic_reporting.core.release_record --check  # the committed record is today's
```

## In short
> For a text that a model wrote, I can say which agent, which prompt, which model and which release made it. Prompts change like code: a file, a review, a test. Before prod, the real models answer 36 fixed questions, and a bad prompt stops the release. Repeats read recorded replies, so they are free.

## New words
| Word | Meaning |
|---|---|
| hash | A short fingerprint of a text; another text gives another hash |
| trace | The record of one answer: every step, model call and tool, with time and cost |
| promote | Moving the exact release that dev ran to prod |
| fake provider | A stand-in for the model that gives fixed replies, for tests without network and cost |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

- **Files:** `agents/<agent>/prompts/<name>.md` and `agents/<agent>/agent.yaml`. The word for the pattern comes from [ADR-0045](0045-which-agent-pattern-for-which-job.md).
- **The dollar limit in `agent.yaml`** (`limits.cost_usd`) is a number only where code stops the run at it: the report ($0.05, `REPORT_MAX_USD`) and the investigation ($0.02, its own `caps.usd`). Everywhere else it is the word `none`, and a comment beside it says what does apply: a person's daily cap, the whole system's daily budget, or the demand agent's number of reviews a day.
- **Stamps on the trace of a text model call:** agent, prompt name and hash, release (`core/stamps.py`). Never the prompt's text.
- **The release record** (`release.json`, written by `.github/workflows/deploy.yml`) holds the release, the commit, the two images, two file hashes and the run id. For each agent it also holds the hashes of its prompts, models, skills and specs.
- **The gate** (`eval/release_gate.py`) runs in `promote.yml`, in the release's own commit, before anything in AWS changes.
  - It compares the release with the one prod runs now, and asks only the agents whose hashes differ. Every other agent keeps its last score.
  - The questions are in each agent's `evals/gate.json`: sales chat 12, investigation 7, demand agent 6, action 5, report 4. The pass mark is in its `agent.yaml`. The improvement team has none: its [proof](0058-the-improvement-team.md) measures it.
  - Below a mark, the promote is refused. So is a run that reaches $0.10: it writes nothing.
  - Scores go to `releases/<sha7>/scores.json`. The Quality page reads `releases/score_history.json`.
  - A release made before the gate passes without a test, so that going back always works.
- **A recorded reply** is kept under the hash of model, prompt and settings, in dev's bucket under `recorded-replies/`, never in this public repo. A reply that is read back costs nothing.
- **One word, two things:** "recorded replies" are for tests. A "replay" is the button that runs a past month again ([ADR-0053](0053-sales-control-tower.md)).

**A prompt change matters: one measured case.** The first prompt of the demand agent's note gave 14 of 14 notes that passed the code check. One of them still said that a miss was "within the 80% band", with true numbers. Only reading the notes showed it. The prompt and the check were both changed ([evidence](../evidence/a2a_demand_agent.md), section 6). So the gate needs questions that come from failures, not only more questions.

**Prices for a million tokens**, in and out, Mumbai (`agentic_reporting/core/providers/pricing.py`): Gemma 3 12B $0.11 and $0.34; Gemma 3 4B $0.05 and $0.09; DeepSeek V3.2 $0.74 and $2.22.

</details>
