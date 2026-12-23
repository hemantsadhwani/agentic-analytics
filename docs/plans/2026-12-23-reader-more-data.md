# Plan: train the question reader again, with more data where it is weak

**Size:** risky (a new model version can change what visitors see)
**Date:** 2026-12-23
**Status:** on hold, the owner's decision of 23 Dec 2026. Nothing generated, trained or spent.

## Goal
A new version of the fine-tuned reader reads more plain-words questions right than today's version, on questions neither
has seen. If it does not, today's version stays.

The **reader** is Amazon Nova Micro, fine-tuned on Bedrock. It stays serverless: paid per call, nothing running when idle.

## Where it is weak (measured 23 Dec 2026, 60 development questions, one pass)
It read 49 right and 11 not. The 11 fall into five groups:

| Weakness | Misread | Example |
|---|---|---|
| Picks the wrong column for a value | 4 | "Pacific" as a region, not a territory group |
| Words that are not a filter, or a filter dropped | 2 | "the *least* profit" read as a filter |
| Everyday words for a measure or a time | 2 | "How many black products did we sell" read as sales, not units |
| A period against a named period | 1 | "Q4 2012 vs Q4 2011" |
| Should ask back or refuse | 2 | "Average units per order" |

Rankings are a sixth. Only 138 of the 1,325 ranking examples say "most", "least" or "fewest". That is the wording where
it writes `desc`. Code now handles that case, so better data makes it rarer but is no longer the only defence.

## Changes
1. **About 3,000 new training examples**, on top of today's 9,480, aimed at the six weaknesses. Made by our generator and
   checked by the product's own parsers, as before. Then DeepSeek V3.2 rewords them and code checks them again.
2. **A label check for ranking direction.** One of today's rows is wrong: "Show the 15 biggest discounts" is labelled bottom.
   The new check refuses such rows.
3. **60 new development questions.** Today's 60 have been used for tuning too often.
4. **A third sealed set of 140 questions**, written before training, run once. The first two are spent.
5. **One training run** of Nova Micro with the same settings as the live version, then a serverless deployment.

## Reuse
`finetuning/reader/` has every step: `generate.py`, `verify.py`, `reword.py`, `nova_job.py`, `arms.py`, `gate.py`.

## Cost
| Item | Estimate |
|---|---|
| Rewording about 3,000 rows | $0.30 |
| Training about 12,500 rows (last run: 9,480 rows for $8.53) | $11.25 |
| Development and sealed runs | $0.50 |
| **Total, once** | **about $12** |
| Keeping one more model until the old one is deleted | $1.95 a month |

These are estimates from token counts at the list price read on 6 Dec 2026. The price is read again before the run, and the run
stops if the estimate passes $13.

## Proof, fixed before training
The new version replaces the live one only if **all** of these hold on the sealed set, with both versions run on it side by side
through today's product checks:

1. It gives more readings that are right and pass the checks than the live version, by at least 5 points.
2. Wrong readings that pass the checks: at most 2% of all questions, and no more than the live version.
3. Questions that should be refused but are answered: at most 2%.
4. Typical read time: no slower than the live version by more than 10%.
5. The 27 golden questions still pass through the dev site.

If any fails, the live version stays and the result is written down. The sealed set is not run a second time.

## Order
Data and its checks, then the two question sets, then training (the last run took 66 minutes), then the development set. The
sealed run comes only if the development result is better. Then dev, every chip in Chrome, and prod after a separate yes.

## Risk and rollback
- **It may get worse somewhere else.** The sealed comparison is there to catch that.
- **Rollback:** the live deployment is kept until the new one has run on prod for two weeks. Going back is one setting
  (the reader's address) and a promote. The permission lines already cover any reader deployment in us-east-1.

## Out of scope
A bigger or different model, a GPU server, new metrics such as averages, and the request format.

## Done first, without training
Code now moves a value to its column when only one column has it (ADR-0032). That fixed all 4 questions of the first
weakness in the table. Measure again before spending: fewer questions are left for a new version to win.
