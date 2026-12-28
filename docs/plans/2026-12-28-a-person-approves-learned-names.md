# Plan: every learned word waits for one person's yes

**Size:** risky (it changes how a word goes live, and which words the product stores)
**Date:** 2026-12-28
**Status:** approved by the owner on 28 Dec 2026 ("way A" of ADR-0046). Built on branch `r2-person-approves`. Off, not deployed.

## Goal
No learned word reaches anybody before a named person has said yes to exactly that word, in that place, with that meaning.

## Changes
| File | What changes |
|---|---|
| `learning/approvals.py` (new) | A yes, a waiting word, and what a yes covers |
| `learning/library.py` | The gate: the pointer moves only to a version in which every word has a yes |
| `learning/asking.py` (new) | What the person sees: made by code, to help to say no |
| `learning/job.py`, `learning/testing.py` (new, moved out of `steps.py`) | `steps.py` is near its limit; a move without a change |
| `learning/steps.py`, `desk.py` | New words wait; words with a yes are tested again and start their trial |
| `learning/__main__.py` | `waiting`, `yes`, `no` |
| `learning/words.py`, `routing.py`, `evidence.py` | The two known faults, and signs such as "%" that make another word |
| `infra/modules/app/learning.tf` | The job may not write the file with the yeses |
| `eval/learning_people.py`, `learning_rounds.py`, `learning_proof3.py` (new) | Stand-in people, and the third proof in rounds |

## Reuse
`Library._change` for a list with safe writes, `papers._yaml` for the text, `paid.questions_for` for the example questions, `learning_real.py` for the models and the sign-in, `learning_proof.py` for the hash and the one run. New product code reads no sales rows; the example questions carry no number.

## Steps
1. The faults, tests first.
2. The gate and the list, tests first.
3. The command and what it shows.
4. The third proof, played on the spent lists with stand-in models.
5. ADR-0046, the runbook, README, architecture, CLAUDE.md.

## Proof
- `pytest -q tests/test_learning_*.py`
- `python -m eval.learning_eval --set dev` and `--set proof`, offline.
- `proof3`, on the real models, is run after this work by somebody else. Its conditions are in ADR-0046, written before the run.

## Cost
$0 for the build. At most one paid run on the development crowd, $0.15. The third proof: at most $0.30.

## Out of scope
A web page for the approver, a sign-in for the command, any change while the loop is off.

## Rollback
The loop is off by default. `git revert` of the branch brings the old design back; nothing is stored anywhere yet.

## Record
**What changed.** No learned word goes live without a named person's yes. The older design is described in ADR-0046 as history.

**Different from the plan.**

- `learning/blocks.py` is new too: the held and refused words moved out of `library.py`, which would have passed 400 lines.
- Terraform denies the job the file with the yeses, on top of the missing code path. No bootstrap right was added.
- A word that waits is tested before a person sees it, so nobody is asked about a word that fails.
- The crowds now talk for five months, and six in the third proof: every word waits a month for its yes.

**Runs.** Offline, the development crowd and the first spent list pass. The rehearsal of the third proof on both spent lists learns 15 of 20 true words, where 16 are needed. The one paid run on the development crowd learned 5 of 10, with no false word live, for $0.060: the model that plays the person said no to four true words. The paper was made clearer after it, and that has not been tried on the real models.

**Added later the same day, by the owner's decision.** The owner answers in the third proof, in place of a model, on a local page (`eval/learning_owner.py`, `learning_owner_page.html`). An interrupted run can go on without a second paid question (`eval/learning_tape.py`). A German noun is no longer taken for a person's name (`capital_nouns` in `specs/learning.yaml`). The rehearsal still learned 15 of 20 true words. Then `country_people` went from 6 to 4, the number at which a person is asked, also by the owner's decision: 17 of 20.

**The third proof ran on 28 Dec 2026 and failed:** 15 of 30 true words, 24 needed; no false word live; every other condition held; $0.154. An AI answered in place of the owner. ADR-0046 says where the words were lost.

**The fourth proof, the same day, after three repairs (approved by the owner):** no result. It reached its cap of $0.30, and it could not have passed. ADR-0046 has the details.

**Open.** Nothing in this plan. The loop stays off.
