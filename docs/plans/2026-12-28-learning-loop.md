# Plan: the product learns new names by itself

**Size:** risky (it changes how a live question is read, stores a trace of what people type, and adds a scheduled job)
**Date:** 2026-12-28
**Status:** approved by the owner on 27 Dec 2026 as release 2 of the build plan. Built on branch `r2-learning`. Not deployed. **Both proofs failed, so the goal below was not reached** (see Record).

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
- `ingest/handler.py` and `ingest.tf` are the pattern for the function and the state machine. The schedule in `pipeline.tf` gives the monthly start.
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
- The feature: `learning_paused = true`. It is off by default (`learning_enabled = false`); once on, turning that back would delete resources, which the deploy refuses.

## Record
**The result: both proofs on the real models failed.** First 0 of 10 true words learned. Then, on a list nobody who built this had seen, 5 of 10, and 2 false words went live. The product must not learn words without a person as it is built now. ADR-0046 has the reason for each word, the three ways forward and the recommendation: every new word waits for one person's yes, and the loop stays off until that is built and proved.

**What changed.** The app can save words it does not know (`agentic_reporting/learning/`), a monthly job can learn them, and answers can use them. All of it is off by default: nothing was deployed, and no AWS store was written.

**Why.** People use their own words, and adding each one by hand does not keep up.

**First proof: failed.** One run on the real models, 27 Dec 2026, `eval/results/learning_proof.json`:

- 0 of 10 true words were learned (8 were needed).
- No false word went live, and no answer on the test set changed.
- There was no learned word to roll back, so that part failed too.

All 20 words were judged as the crowd file says. One of them, "sell-in", clashed with the ordinary words "sell in" in a test question. The code blamed all ten words for it and released none.

**After the run.** The fault is fixed, with tests that failed first. The proof crowd then passed offline with a stand-in model that knows the answers, and the development crowd passed on the real models (10 of 11 true, 0 of 12 false). Neither is a proof. A new proof needs a new crowd, written before its run. That is the owner's decision.

**Different from the plan.**

- The offline proof runs twice: with a drafter that tells the truth, and with one that agrees with everybody. Four of the ten false words can only be stopped by a model; the crowd file marked them before any run.
- A pause switch was added.
- A person who objects to a word of the shared vocabulary ("no, by turnover I meant margin") is not recorded. The word keeps its meaning, but the owner gets no file about it.

**After the review, 28 Dec 2026.** An independent review of the branch found faults, and each became a test that failed first (`tests/test_learning_safeguards.py`). The large ones:

- A spelling nobody had explained went live next to a near one, or blocked it. Now each spelling is drafted, tested and released alone. Only spellings with the same letters count their people together.
- Words nobody had explained were saved, names among them. Now only the one explained word of a question is saved, and nothing of an anonymous visitor. This changes step 1 of this plan ("collect every word not understood"): no decision needed those words.
- The paid questions did not hold the new word. Now they do, and a failure drops that word only.
- A rolled-back step was made again by the next run, and an owner's no was forgotten. Both are kept now.

**After the second look, 28 Dec 2026.** It closed most of these and found more (`tests/test_learning_recheck.py`, `tests/test_learning_proof.py`). The large ones:

- Two accounts were enough for a phrase that was near a known word in meaning. Nearness is gone, and the embedding model with it.
- A no for one country did nothing once the word held everywhere, and a refused word came back with an old version.
- A click on the product's own suggestion counted as an explanation.
- A model that was away made a word look refused, and a proof look failed. The proof's harness now tells "no result" from "failed", and uses the list up only after each model has answered once.

**What the failed proof did and did not show.** Nothing was released in that run. So "no false word went live" and "no answer changed" were true for an empty reason. So a second proof was run, on words nobody who built this had seen.

The corrected development crowd ran twice on the real models. The first run let one false word go live: the model and the people both took "sell-out" for reseller sales. Such trade measures now go to the owner. The second run learned 9 of 10 true words and none of the 13 false ones. This crowd is for development, so it proves nothing. A third run, after the second look, learned 8 of 10 and none of the 13; nothing was changed after it.

**Second proof: failed.** One run on the real models at commit f979923, 28 Dec 2026, $0.048, `eval/results/learning_proof2.json`:

- 5 of 10 true words were learned (8 were needed).
- 2 false words went live: "fixies" and "TTC figure". The script counted only the first. It now also counts a false word inside a live phrase; the committed result was not rewritten.
- No answer on the test set changed, and one word was rolled back.

**After it.** The spent list was played again offline to explain each word. Two plain faults were found. They are written down as tests that are expected to fail, and are not fixed. No rule, list or threshold was changed: that would tune the loop to a list it has seen.

**Spent on models:** $0.44 of $1.
