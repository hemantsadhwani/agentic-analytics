# 58. How does a mistake become an improvement?

**Status:** Built 29 Dec 2026. Its AWS half is on dev since 29 Dec 2026, not on prod, and has never run. Its GitHub half still needs [the owner's steps](../runbooks/improvement_team.md). It replaces the learning loop of [ADR-0046](0046-learning-new-names.md). The proof below was written before anything was built; **it has not run**.

**In one line:** A second team of agents reads the failures, writes a test that fails, changes a prompt or a spec, and opens a pull request that a person approves.

## The problem
The product collects failures, and fixing them is hand work: read, guess, change a prompt, hope.
The first try to improve by itself was a loop that learned new words. It learned 15 of 30 true words, and 24 were needed. It repaired one kind of failure only.

## What we chose

```mermaid
flowchart LR
    F[Feedback file] --> G[Code groups the failures]
    G --> D[Agents diagnose: read only]
    D -->|typed diagnosis| T[Agent writes a test; code proves it fails]
    T --> X[Agent changes a prompt or a spec]
    X --> K{Gate: code}
    K -- passes --> P[Pull request: a person approves]
    K -- fails --> N[Dropped, with a note]
```

- **First a failing test, then a fix.** Without a test that fails today, there is nothing to repair.
- **The fixer may change prompts and specs only.** A path rule in code refuses every other file.
- **Two sides, two sets of rights.** One side reads users' traces and cannot write the repo. The other writes the repo and sees only typed diagnoses.
- **The gate is code, with a hidden set.** The fixer never sees those questions, so it cannot write to them.
- **Nothing merges by itself.**

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Go on with the learning loop | Four runs, no pass. It finds the easy words, and each new list shows new ways to lose one |
| Let the agents change code | A wrong prompt gives a wrong sentence, which checks can catch. Wrong code can remove the check |
| Tune a model on the feedback | It needs far more examples than there are, and nobody can read what changed |
| Release the fix without a person | The gate knows only the questions it has |

## What it cannot do yet
- **Its worth is not known.** The proof on real models has not run. It decides.
- Planted faults are cleaner than real ones. A pass does not show that it repairs what real users meet.
- A fault that lies in the code is only reported.
- The hidden set is hidden from the agents, not from people. This repo is public.

## Try it
This runs all steps on the 20 faults with a scripted model, for free. It shows that the steps fit together. It says nothing about the real models:
```
python -m eval.improvement_proof --fake
```
How it is built and started: [the team's README](../../agentic_reporting/agents/improvement/README.md) and [the runbook](../runbooks/improvement_team.md).

## In short
> Failures go to a second team. It writes a test that fails, then changes a prompt until the test passes and nothing else got worse. It cannot touch code, and a person approves each change. I plant twenty faults and count how many it finds and repairs. The marks were fixed first, and I report the result whatever it is.

## New words
| Word | Meaning |
|---|---|
| planted fault | A mistake put in on purpose, so that finding it can be counted |
| hidden set | Test questions that the agents who write the fix never see |
| spec | A YAML file with the product's fixed knowledge, such as what a metric means |
| pull request | A proposed change that a person reads before it goes in |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The proof, written on 29 Dec 2026, before the build.** 20 planted faults, such as a rule removed from a prompt or a wrong word in a spec. The list is hashed first, and the run happens once.

| Mark | Needed |
|---|---|
| Faults found | at least 14 of 20 |
| Faults fixed | at least 10 of 20 |
| Bad fixes that pass the gate | at most 1 |

The numbers are reported whatever they show. Until then nothing is claimed for this team.

**The steps.**

| Step | Who | Rights |
|---|---|---|
| Collect | code | reads the feedback file and the Operations records |
| Group by agent, signal, reason and prompt hash; name the group | code, then Gemma 3 12B | the same |
| Diagnose, one agent for each group, at most 5 at once | Gemma 3 12B | read only: traces, that agent's prompt and spec |
| Write the failing test | DeepSeek V3.2; code proves that it fails today | tests only |
| Fix | DeepSeek V3.2 | the one file of the diagnosis: a prompt (`agents/*/prompts/`, `skills/*/prompts/`, `demand_agent/prompts/`) or a spec (`specs/*.yaml`) |
| Gate | code | new tests pass; the agent's set and the hidden set do not drop; cost and time within 10% |
| Note and pull request | code | a person approves |

**Locked all the same:** the prompt a tuned model was trained on, the document screen's prompts, the two specs that hold access rules and table shapes, and the team's own prompts. A passing test is not enough to change those.

**No planted fault** lies in the action agent or in the improvement team itself.

The first three run on AWS (Step Functions, weekly and on demand). The others run in GitHub Actions and read only the typed diagnoses in S3.

**What the learning loop leaves behind.** Its third proof learned 15 of 30 true words, with no false word live (`eval/results/learning_proof3.json`). Its fourth run ended at its spending cap, without a result (`eval/results/learning_proof4.json`). One part stays: the code that notices when a person corrects the chat. It becomes the signal `correction` ([ADR-0056](0056-one-feedback-record.md)).

**Its limits as a proof.** Twenty faults are few: one fault is five points of a hundred. The faults are made by the same people who build the team.

</details>
