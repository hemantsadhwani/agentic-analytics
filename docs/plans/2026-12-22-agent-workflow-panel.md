# Plan: the "Agent workflow" panel

**Size:** feature (page only; no change to the service)
**Date:** 2026-12-22
**Decided by the owner, 22 Dec 2026:** build all three changes and push to dev; prod waits for a separate yes.

## Goal
A visitor can open one panel under any answer and see each step it took, and whether code, a guardrail, a tool
or a named model did it.

## What was wrong (seen on dev, 0edd396)
- The steps stayed on the page only as small grey text at the bottom, called "Steps it ran".
- The first step showed the raw word "guardrail": it had no display text.
- The footer named two models, all in Mumbai. The page also uses DeepSeek V3.2, Nova Lite and the fine-tuned Nova Micro.

## Changes
| File | What changes |
|---|---|
| `web/src/blocks/workflow.ts` (new) | Who did each step, read from the answer's own trace |
| `web/src/blocks/components/WorkflowPanel.tsx` (new) | The panel, above "Show the work" and "Trace", closed by default |
| `web/src/blocks/components/StepTree.tsx` (new) | The step drawing, moved out of `AnswerView.tsx`, now with a tag per step |
| `web/src/blocks/labels.ts` | Words for `guardrail`; the steps whose doer never changes; short model names |
| `web/src/components/Layout.tsx` | The footer names every model and where it runs |

## The one decision
The same step can be a model's for one question and code's for the next: `write_sql` calls Gemma for "sales by
month", and is compiled by code when the fine-tuned reader read the question. So a tag is never fixed per step name
unless the doer never changes. The rest are matched to the trace, step by step. If the trace and the steps do not
line up, those steps get no tag. While an answer is still running there is no trace yet, so they are untagged until it ends.

## Reuse
The step events (ADR-0031), the trace block (ADR-0037), the `Collapsible` the other two panels use.

## Proof
`npx vitest run`, `npx playwright test --project=mocked`, lint and build; then every chip on dev.

## Out of scope
The service, the trace itself, and tags on an investigation's steps. Its agents' steps overlap and its trace is cut
short, so only the code steps could be tagged, and 12 model calls would look like none (seen in the local check). Its
run board already says which agent uses a model.

## Record
- **What changed.** The panel, a tag per step, words for the guardrail step, and a complete footer.
- **Why.** The steps were nearly invisible, and nothing on the page said which of them a model did.
- **Proof (laptop, 22 Dec 2026).** 177 unit and 60 page tests, lint, types and build pass; the Python suite is unchanged
  (3,212 passed, 81 skipped). In Chrome, the new page against dev's service: the chips and two investigations.
