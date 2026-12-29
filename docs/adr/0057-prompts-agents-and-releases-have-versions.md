# 57. Which prompt gave this answer?

**Status:** Decided 29 Dec 2026. Prompt files, `agent.yaml`, stamps, release record and recorded replies are built, not deployed yet. The release gate is not built yet.

**In one line:** Every prompt is a file with a hash, every agent has one page of facts, every release has a record, and no release reaches prod before the real models passed a fixed set of questions.

## The problem
A change of one line in a prompt can change every answer. Today many prompts sit inside Python files.
A trace shows the model of a call, but not which prompt text it was given.
CI tests with a fake model. So a prompt that the real model misreads can pass every test.

## What we chose

```mermaid
flowchart LR
    P[Prompt file and its hash] --> T[On every model call's trace]
    P --> R[Release record: prompts, models, scores by agent]
    Y[agent.yaml] --> R
    R --> G{Release gate: about 30 questions, real models}
    G -- at or above the marks --> O[Prod]
    G -- below --> X[Refused]
```

- **Prompts are files,** one folder for each agent. One loader gives the text and its hash.
- **Each agent has an `agent.yaml`:** job, owner, pattern, models, prompts, tools, limits, tests, and who it talks to.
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
- **The gate is not built yet.** Each `agent.yaml` has a pass mark of 1.0, the rule of today's eval scripts. No mark is set for the gate.
- The release record holds no eval scores yet.
- Recorded replies cover text calls to a model. Embeddings and picture reading are still paid each time.
- 30 questions catch a broken prompt, not a small loss of quality.
- A recorded reply shows what the model said then. The gate must ask it again when a prompt or a model changes.

## Try it
```
python -m agentic_reporting.core.release_record --check
python -m eval.chat_eval --fake
```

## In short
> For any answer I can say which agent, which prompt, which model and which release made it. Prompts change like code: a file, a review, a test. Before prod, the real models answer about thirty fixed questions, and a bad prompt stops the release. Repeats read recorded replies, so they are free.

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
- **Stamps on each model call's trace:** agent, prompt name and hash, release. Never the prompt's text.
- **The release record today** (`.github/workflows/deploy.yml`) holds the release, the commit, the two images, two file hashes and the run id. It gains the hash of the specs, and for each agent its prompt hashes, models and eval scores.
- **The gate** runs against dev's build, and only for agents whose prompt or folder changed. Below the recorded marks, the promote is refused.
- **A recorded reply** is kept under the hash of model, prompt and settings, in S3 under a test prefix, never in this public repo.
- **One word, two things:** "recorded replies" are for tests. A "replay" is the button that runs a past month again ([ADR-0053](0053-sales-control-tower.md)).

**A prompt change matters: one measured case.** The first prompt of the demand agent's note gave 14 of 14 notes that passed the code check. One of them still said that a miss was "within the 80% band", with true numbers. Only reading the notes showed it. The prompt and the check were both changed ([evidence](../evidence/a2a_demand_agent.md), section 6). So the gate needs questions that come from failures, not only more questions.

**Prices for a million tokens**, in and out, Mumbai (`agentic_reporting/core/providers/pricing.py`): Gemma 3 12B $0.11 and $0.34; Gemma 3 4B $0.05 and $0.09; DeepSeek V3.2 $0.74 and $2.22.

</details>
