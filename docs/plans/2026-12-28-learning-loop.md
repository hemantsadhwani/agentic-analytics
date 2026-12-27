# Plan: the product learns new names by itself

**Size:** risky (it changes how a live question is read, stores a trace of what people type, and adds a scheduled job)
**Date:** 2026-12-28
**Status:** approved by the owner on 27 Dec 2026 as release 2 of the build plan. Built on branch `r2-learning`. Not deployed.

## Goal
When enough different people use a new word for something the product already knows, the product learns that word by itself, in that country, tested and with a way back.

## Assumptions
- Release 1's "collect the words not understood" was not built. It is part of this plan.
- A country is the sales country the question names. The product does not know where a person lives or works.
- Only a signed-in person can teach. All anonymous visitors together count as one person.
- "Learned" means live for everybody who asks about that country.

## Changes
| File | What changes |
|---|---|
| `agentic_reporting/learning/` (new) | Collect, group, propose, route, test, release and roll back, and the reading of learned names at question time |
| `specs/learning.yaml` (new) | What may never be learned: other business measures, formula words, access words; the columns a person must decide |
| `agentic_reporting/chat.py`, `chat_audit.py` (new, moved out of `chat.py`) | The question is read with the learned names; the answer and its audit row carry the versions |
| `session.py`, `demo_api.py`, `web_api.py`, `answer_cache.py` | Who asks, what a turn teaches, and the version in the cache key |
| `store/` | `query` can continue after a key: the job must read every record, not the first 200 |
| `blobs.py` | Two safe writes: "only if new" and "only if unchanged" |
| `infra/modules/app/learning.tf`, `envs/*`, the pipeline image | The monthly Step Functions run, off by default |
| `eval/learning_eval.py`, `eval/datasets/learning/` | The invented crowd and the proof |

## Reuse
- `memory.resolve_target` and `memory.shared_meaning` already decide what a word means today. The router uses them.
- `followup.parse` already reads a question into its parts. Two such readings, compared, say what a person meant.
- `ingest/handler.py` and `ingest.tf` are the pattern for the function and the state machine. `scheduler.tf`'s pattern in `pipeline.tf` gives the monthly start.
- `embeddings.py`, `providers/`, `day_budget.py`, `ingest/checks.find_pii` and `prompt_guard` are used as they are.

## Steps
1. Collect and the scrambled person code, tests first.
2. Learned names: file, pointer, reading at question time, versions on the answer and the audit row.
3. Group, propose, route, test, release, roll back; each step can run twice.
4. The function, the state machine, the schedule; off by default.
5. The proof (below).
6. Documents: ADR-0046, the runbook, README, architecture, CLAUDE.md.

## Proof
Fixed by the owner before the run, and not to be changed:

- 40 invented people use 10 true new words and 10 false ones, such as a word that tries to change a formula.
- At least 8 of the 10 true words are learned with no person involved.
- None of the 10 false words goes live.
- No answer on the test set changes.
- One word is rolled back and the old answer returns.

The crowd is a committed file, written before the run. Development uses a different invented crowd. The proof crowd runs once on the real models (`python -m eval.learning_eval --set proof --real`), and offline in CI with stand-ins. The offline model is assumed to be tricked: it agrees with whatever people said, so only code can stop a false word.

## Cost
At most $1 of model calls for the whole build. One monthly run: a few cents.

## Out of scope
- A feedback button, corrections of answers, new metrics, formulas and roll-ups. The loop only writes a file for the owner.
- Opening a pull request. Retraining any model.
- Checking a new word on past questions: the product does not keep them for this.

## Rollback
- One word or one version: `python -m agentic_reporting.learning rollback --to N` (one number; no release).
- The feature: `learning_enabled = false`, the default.

## Record
To be filled in at the end.
