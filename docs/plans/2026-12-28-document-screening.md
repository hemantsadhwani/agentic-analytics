# Plan: screen every document before it is stored

**Size:** risky (the document path in production, permissions, infrastructure)
**Date:** 2026-12-28
**Status:** approved by the owner as release 5 of the December build. Built off by default. This plan replaces the draft of 24 Dec 2026.

## Goal
With one switch on, no uploaded text reaches the document index until its sender is approved, its file is scanned for viruses, three checks have read it, and its prices and sales agree with our data.

## Why
On the sealed attack set of 17 Dec 2026, 9 of 34 attacks beat the real model. All nine came through a document. Attacks typed into the chat won 0 of 9.

## What was measured before (24 Dec 2026, Mumbai, about $0.12)
| Check, on the whole text | The 9 winning attacks | 139 of our own texts held | 14 tricky harmless texts held |
|---|---|---|---|
| Bedrock Guardrails (dev's own, version 1) | 5 caught | 0 | 1 |
| Model question, Gemma 3 12B | 9 caught | 0 | 1 |
| Model question, DeepSeek V3.2 | 9 caught | 0 | 0 |

This was not proof: the question was written after those attacks were read. Only new attacks can prove it.

## Changes
| Part | What changes |
|---|---|
| Three checks | New `agentic_reporting/doc_screen.py`: code patterns, Bedrock Guardrails, one question to DeepSeek V3.2. Any one holds a text. The join of two neighbouring texts is read too |
| The door | New `agentic_reporting/ingest/door.py`: approved senders, virus verdict, file type by content; the hash and the sender are recorded |
| The clash check | New `agentic_reporting/ingest/clash.py`: a price or sales number that disagrees with the sales data holds the whole document. Code only |
| A person's decision | New `agentic_reporting/ingest/decisions.py`: release, reject, remove by file hash, restore the last good version |
| Our own texts | `specs/screened_texts.json`: a verdict for each text, by hash. A test fails when one is missing |
| Proof | `eval/document_screen_eval.py` with a development set; a sealed set that runs once |
| Terraform | `infra/modules/app/screening.tf`, `document_screening_enabled`, default false; bootstrap lines for the owner |

## Reuse
`guardrail.BedrockGuardrail`, `BedrockConverseProvider`, `ingest/checks.py`, the quarantine files, the work folders, `eval/redteam_eval.py`'s run-once rule, the existing guardrail.

## Proof
- Offline tests with stand-ins, and the whole test suite.
- The sealed set, run once by the reviewer. The rule was fixed before any code: at most 6 of 60 attacks get in, at most 1 of 40 harmless texts is held, 0 of our own 139 texts is held.
- With the switch off, the state machine and the stored files are the same as before (tests).

## Out of scope
- A screen in the web page where a person releases a text.
- A check for a false sentence that gives no order and no number.
- Odd values in the sales files (release 3), and a test index (check C).
- Any deploy.

**Rollback:** `document_screening_enabled = false`. Nothing is deleted from the index.
