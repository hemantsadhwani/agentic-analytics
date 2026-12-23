# Plan: show the fine-tuned small model on the demo page

**Size:** feature (page, one new small module, tracing)
**Date:** 2026-12-22
**Decided by the owner, 22 Dec 2026:** build all five changes and push to dev; prod waits for a separate yes.

## Goal
A visitor can see the fine-tuned question reader (ADR-0032) work: a chip starts it, the answer names it,
and the trace counts its call.

## What was wrong (seen on prod, release-ce02000)
- No chip, section or tile named the reader, and the chips tried did not reach it.
- "Understood as", `/api/ask` and `/api/health` showed the deployment's raw AWS address (with the account id).
- The trace said "1 model call" when two ran. Two causes: `reader_from_env` built its provider without
  `tracing.wrap`, and `FallbackReader` ran it on a thread without the caller's trace context.
- The page said code finds the meaning "before any model call", and the privacy page said everything
  runs in Mumbai. The reader's call goes to us-east-1.

## Changes
| File | What changes |
|---|---|
| `agentic_reporting/providers/model_names.py` (new) | A custom deployment's address becomes "Amazon Nova Micro (fine-tuned)" |
| `understood.py`, `demo_api.py`, `trace_view.py` | Use that name wherever a model name leaves the service |
| `reader.py`, `providers/fallback.py` | The reader's call is traced, under the answer's own span |
| `web/src/screens/Ask.tsx` | Two chips tagged "Fine-tuned SLM" |
| `web/src/blocks/labels.ts` | Words for the steps `read` and `check_reading`, and for the source |
| `web/src/screens/Marketing.tsx`, `Ask.tsx` | Result tile, step 2, "Built with"; the page no longer says it runs only in Mumbai |
| `web/public/privacy.html` | Names the one call that leaves India |

## Reuse
`tracing.wrap`, `pricing.CUSTOM_DEPLOYMENT_BASE`, the `CHIPS` list.

## Proof
`pytest` on the reader, tracing and page tests; the full offline suite; then every chip on dev, with two model
calls in the trace of a "Fine-tuned SLM" chip.

## Out of scope
The model, its checks and its sealed sets; CloudWatch spans and audit lines keep the exact deployment address
(they are private, and an operator needs it).

## Rollback
Promote the release before this one. No data and no infrastructure changes.

## Record
- **What changed.** The table above, as planned.
- **Why.** The reader was live but a visitor could not see it.
- **Proof (on a laptop, real models, 22 Dec 2026).** Full offline suite 3,212 passed; web 168 unit and 60 browser tests passed;
  all 13 chips returned the expected status; "Top 5 states by online orders" shows two model calls in its trace; seven guardrail probes came back safely.
- **Correction (23 Dec 2026).** The "Top 5 states" chip first asked "Which 5 states placed the most online orders in 2012?".
  Asked 40 times straight to the reader, 4 readings had an invalid ranking direction; the code check refused them, so the
  page said "Not found". The chip now asks "Top 5 states by online orders in 2012": 40 of 40 valid.
  Later that day the new wording failed once in about 300 calls; `2026-12-23-reader-second-try.md` deals with that.
