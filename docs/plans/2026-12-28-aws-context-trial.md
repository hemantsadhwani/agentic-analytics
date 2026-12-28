# Plan: AWS Context drafts the ontology, a trial

**Goal.** Know, from a measured run, how much of our hand-written ontology AWS Context can draft from the table catalogue alone.

## What the service offers (read on 28 Dec 2026)
- Drafting an ontology is in **preview**. It reads **documents**, not Glue tables. So the trial writes the catalogue into one document.
- `StartOntologyInduction` takes the document in the request. `GetOntology` gives the draft back as Turtle. `DeleteOntology`
  removes the draft and its run together. No Glue copy, no graph and no role are needed.
- It runs in Ireland (`eu-west-1`), not in Mumbai.

## Changes
| File | What |
|---|---|
| `eval/context_trial.py` | Writes the document, starts the draft, saves the Turtle, deletes everything |
| `eval/results/context_trial_*` | The documents, both drafts, the scores with the line that proves each |
| `docs/adr/0052-*.md` | The decision, written after the run |

## What is sent
Table and column names of the gold tables, without `dim_customer` and `dim_store.annual_sales`, and four short name lists: categories, subcategories,
territories, promotion types. **No sales rows, no totals, no people, no questions.**

Two runs, because our column comments already explain some meanings:

| Run | The document holds |
|---|---|
| A | names and types only |
| B | names, types and our comments |

## How it is scored (fixed before the run)
Against `specs/metrics.yaml` and `specs/entities.yaml`. Six of our 19 metrics belong to the operations sample, which is not in
these tables. So the score is out of **13 metrics**, and the product, territory and promotion entities.

| Mark | A metric gets it when |
|---|---|
| Right | the draft names the measure **and** says how to calculate it, and that equals our formula |
| Named only | the draft has the measure, without a formula |
| Wrong | the draft gives another formula |
| Missed | it is not there |

An entity is right when the draft has the thing and the same parent. Extra things in the draft are counted and listed.
Each mark is given by reading the draft, and is saved with the draft's own words.

## What decides
- **Useful as the first draft for a new country:** at least 10 of 13 metrics right or named, and at least 80% of the entities right, in run B.
- **It may never go live by itself** if one formula is wrong. Our code and a person stay between the draft and the product.

## Out of scope
Dev and prod, agent contexts, connections, learning from traces, publishing the draft.

## Cost and way back
Expected $0: the first 3,750 agent units are free, once. After that $0.04 a unit. The pages do not say how many units a draft uses,
so run A goes first and is cancelled after 20 minutes. Everything is deleted at the end.

## Record (28 Dec 2026)
- **What changed.** Two drafts were made in Ireland, saved, scored and deleted.
- **Why.** To know what AWS Context takes off our hands: the things and links, not the metrics. It failed the pass mark.
- **Proof.** `eval/results/context_trial_scores.json`, [ADR-0052](../adr/0052-aws-context-drafts-things-not-metrics.md).
