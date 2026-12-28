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
