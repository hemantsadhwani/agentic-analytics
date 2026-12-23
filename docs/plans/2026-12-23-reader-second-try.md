# Plan: ask the question reader once more when its reply is invalid

**Size:** feature (one small change in the service; it changes a rule in ADR-0032)
**Date:** 2026-12-23
**Status:** approved by the owner on 23 Dec 2026; prod waits for a separate yes.

## What changed while building (read this first)
**The plan below failed its own test.** With only a second call, 12 of 150 replies still ended invalid and 2 timed out;
the pass mark was 2. An hour after the first measurement the reader slipped on 36 of 150 first replies, not 1 in 20.
So the build adds the two things this plan had left out:
- code reads the `desc` spelling, but only when the question's words agree on the direction;
- every ranking's direction is checked, which was under "Not now". A test showed that an opposite ranking was answered.

The second call stays for other invalid replies. Result on the same test: 150 of 150 right. Details: ADR-0032.

## Goal
When the reader's reply is not a valid request, code asks it the same question once more. A visitor then sees
"Not found" less often on ranking questions.

The **reader** is our fine-tuned small model (Amazon Nova Micro). It turns a question into a small JSON request.
**Invalid** means the reply does not fit that request's shape, so code refuses it.

## What happens today
```
question -> reader -> valid?   yes -> code checks it -> SQL -> answer
                               no  -> "Not found"
```
With this change, "no" leads to one more call. A second "no" gives today's answer.

## What was measured (23 Dec 2026, the deployed reader, development questions only)
| Questions | Invalid first replies | Fixed by a second call |
|---|---|---|
| "Which 5 states placed the most online orders in 2012?" | 14 of 274 | 14 of 14 |
| Other ranking questions | 3 of 212 | 2 of 3 |
| Everything else in the development set | 8 of 208 | 0 of 8 |

- **It fixes chance failures.** The reader usually writes `"order":"top","n":5`. Sometimes it writes
  `"order":"desc","limit":5`. Asked again, it usually gets it right.
- **It does not fix questions the reader never learned.** All 8 came from two questions, such as "Average units per
  order for resellers last quarter". Those need training data, or are not in our metrics.
- **No wrong reading got through.** Of the 25 second replies, 2 were wrong, and the existing checks refused both.
- **Time.** Both calls together took 1.8 s (median) and 2.0 s at most. The reader's limit is 4 s.

## Changes
| File | What changes |
|---|---|
| `agentic_reporting/providers/plain_json.py` | An invalid reply is asked once more. Tokens, cost and calls of both are added up |
| `agentic_reporting/demo_api.py` | The audit line records how many reader calls a question took |
| `tests/test_reader_wiring.py`, `tests/test_reader_shown.py`, `tests/test_demo_api.py` | The cases under "Proof" |
| `docs/adr/0032-tuned-question-reader.md` | The new rule, why, and the table above |
| `docs/plans/2026-12-22-show-the-tuned-reader.md` | "40 of 40 valid" gets the later result: 1 failure in about 300 |

## Rules it keeps
- **One second call, never more.**
- **Only for an invalid reply.** A refusal, a question back, a failed check, a timeout or an error is not asked again.
- **The same 4 s limit covers both calls.** If the first is slow, the second is cut off and the visitor gets today's answer.
- **The same checks.** A second reading is checked exactly like a first one.

## The other way, and why not (as planned; now built with a direction check)
Code could translate `desc` into `top` and `limit` into `n`, with no second call. **That could show the opposite
ranking.** Asked for the 5 subcategories with the *least* profit, the reader once wrote `"desc":true`. Translated, that
becomes the *most* profit. The checks confirm the number 5 is in the question, but not the direction, so nothing would
stop it. Asked again, the reader read that question correctly.

## Reuse
`FallbackReader` already holds the 4 s limit. `Reading` already counts calls and cost. The page's workflow panel already
handles two calls inside one step.

## Proof
1. **Tests first, offline** (`pytest tests/test_reader_wiring.py tests/test_reader_shown.py`):
   - invalid, then valid: answered, two calls, both costs counted;
   - invalid twice: today's answer, two calls, never three;
   - a refusal or a failed check: one call;
   - a slow second call: stopped at the limit, today's answer;
   - the public answer shows two reader calls in its trace and no AWS address.
2. **The full offline suite and CI**, as for every release.
3. **The real reader, before the push:** the old chip wording 150 times. Pass: at most 2 end invalid (about 8 without
   the change).
4. **On dev:** all 13 chips in Chrome, and "Top 5 states" 40 times.

The sealed test sets are not run again. The model is unchanged, and those sets are spent.

## Cost
About $0.00002 for each second call. Nothing when idle. No infrastructure change.

## Out of scope
Training the reader again, the prompt, the 4 s limit, and the published 76.4% score. That score was measured without a
second call and stays as it is.

## Not now
- **Check the ranking direction in code** ("least" must mean bottom). Today a valid reading with the wrong direction
  would pass. It was not seen in these runs. It deserves its own small change.
- Training rows for the two questions the reader never reads.

## Rollback
Promote `release-2b0c8c4`. No data changes.

## Record
- **What changed.** `metric_words.ranking_direction`; the direction check in `reader.check_request`; the `desc` spelling and the
  second call in `providers/plain_json.py`; two fields on the log line.
- **Why.** Ranking questions said "Not found" by chance, and an opposite ranking could have been shown.
- **Proof (laptop, 23 Dec 2026).** Python suite 3,229 passed, 81 skipped; the offline evals and lint pass; 270 real reader
  calls as described in ADR-0032.
