# 52. Can AWS Context draft our ontology for us?

**Status:** chosen 28 Dec 2026, after two measured drafts. It may help with a new country's things and links. It does not write our metrics.

> The trial's script was removed (`eval/context_trial.py`). The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

**In one line:** from our table catalogue it drafted the business things and their links in 83 seconds, but 1 of our 13 sales metrics.

## The problem
Our ontology is written by hand. That does not scale to many countries. AWS Context can draft an ontology. How much of the
hand work does it really take away?

## What we chose

```mermaid
flowchart LR
    C[Table and column names] --> X[AWS Context, Ireland: a draft]
    X --> T[Things and links: a first draft]
    X -. almost none .-> M[Metrics and formulas]
    T --> P[A person reviews]
    M2[The business owner's formulas] --> P
    P --> S[Our files in git: code enforces them]
```

- **It may draft things and links.** Products, territories, stores, orders, and how they hang together.
- **Metrics stay with their owner.** Margin did not appear in either draft, in dollars or in percent.
- **Nothing goes live from a draft.** A person reviews it, and our tests run, as for any change.
- **It is not part of the product.** Drafting is a preview, and it is not offered in Mumbai.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Let AWS Context own the ontology | It missed 12 of 13 metrics, and a user's answer depends on exactly those |
| Drop it, and write everything by hand | The things and links were mostly right, in under two minutes |
| Copy the sales data to Ireland, so it can learn more | Sales data stays in Asia Pacific. The trial sent names only |

## What it cannot do yet
- One draft for each input. A second try could differ.
- It read our catalogue only. A company's own glossary or approved queries may give it the formulas. That was not tried.
- Our tables have clean names. A messy source would score lower.

## Try it
```
python -m eval.context_trial --run comments
```

## In short
> "I tried AWS Context on our own catalogue and scored it against the ontology we had reviewed. I fixed the pass mark first: 10 of
> 13 metrics and 80% of the entities. It failed: 1 metric and 7 of 12 entities, though 4 more were there as plain details. So it
> is a fast first draft for the things and their links. What margin means still comes from the business, and code enforces it."

## New words
| Word | Meaning |
|---|---|
| ontology | The agreed list of business things, their links, and what each number means |
| Turtle | A plain text format for an ontology. AWS Context gives its draft back in it |
| AWS Context | An AWS service that builds a map of a company's data for agents |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

The rules and the pass mark were committed before the first run ([plan](../plans/2026-12-28-aws-context-trial.md)). Scores with the
draft's own words: `eval/results/context_trial_scores.json`. The documents sent and both drafts are beside it.

| | Run A: names and types | Run B: with our column comments | Pass mark (run B) |
|---|---|---|---|
| Time for the draft | 83 s | 83 s | |
| Metrics right, with the formula | 1 of 13 (total sales) | 1 of 13 (total orders) | 10 of 13 right or named |
| Metrics with a wrong formula | 0 | 0 | 0 |
| Entities right, same parent | 6 of 12 | 7 of 12 | 80% |
| Entities there only as a detail, such as colour | 5 | 4 | |
| Entities with another parent | 1 | 1 | |

- **The one metric in run B came from us.** Our comment on `order_number` says "count distinct order_number for orders".
- **The raw columns are there** (sales amount, quantity, cost). A column is not a metric, so they do not count.
- **Run B also drafted "market"**, a territory in one channel. Our table comment explains it.
- **Not scored:** 6 metrics and 3 entities of the operations sample. Their tables were not sent.
- **Three calls are enough:** `StartOntologyInduction`, `GetOntology` with `sourceFormat=TURTLE`, `DeleteOntology`. Both drafts are deleted.
- **Cost:** the first 3,750 agent units are free, once. The service itself showed no count, but the AWS bill of
  28 Dec 2026 does: 7.8 units for the whole trial (two drafts), $0. At $0.04 a unit that would be about $0.31.

</details>
