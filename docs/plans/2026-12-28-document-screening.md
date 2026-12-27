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
| Our own texts | `specs/screened_texts.json`: a verdict for each text, by hash. A test fails when one is missing. `eval/own_texts.py` writes a person's release of a held one |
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

## Record

**What changed (28 Dec 2026).** Everything under "Changes" is built, off by default, and not deployed.

**What came out differently from the plan**
- The virus verdict is read from GuardDuty's event, not from its tag. An uploader could set a tag of that name.
- The sender comes from S3's own event. EventBridge's copy names only the account.
- A guardrail block with LOW confidence is noted, not counted. Counting it held 6 harmless texts instead of 2 and stopped no more attacks.
- Neighbours are read together by the code and the model, not by the guardrail, to save money.
- A document of 81 texts costs $0.12, not the $0.04 we guessed.

**Why.** All nine attacks that beat the real model came through a document.

**After an independent review, the same day.** It found no way past the door or the checks for an uploader, but mistakes around them. Corrected:
- A decision named a place in the file, so it could free another text. It now names the text's hash.
- A decision could replace a live document with an empty one. Now the live one stays.
- The sealed run could end without a file, and an interrupted one was lost. Now every answer is stored, and a run can go on.
- Our marks around a text could be copied. They are random now.
- A virus or an unknown sender ended quietly. It rings the alarm now.
- True numbers were reported as clashes. The rules are narrower.
- A taken-out text could come back in a file saved again. Its words are blocked now.
- Screening had no daily dollar limit. It has one.
- An upload whose texts were all held replaced the live version with nothing. Now the live one stays and the alarm calls a person.
- The sealed run gave one answer for three conditions. It now shows each.

**After a second review, the same day.** Corrected before the sealed run:
- Two runs of the sealed set at once could ask everything twice. A lock refuses the second one.
- Two threads with the same text could both pay, and use two different answers. The first one counts now.
- One command could erase a hold on our own texts. A hold stays, with later readings beside it.
- The sealed run had no rule for an item that never gets an answer. It has one, written down before the run.

And in the product:
- A live file whose texts are all held today leaves the index.
- A take-out blocks only the texts a person names, everywhere, and says what is still live. A person can unblock one.
- `held` shows the words that were read. The PDF alone can hide them.
- A take-out during another upload no longer leaves an empty document.
- One currency word in a title no longer switches the clash check off.

**Not done, on purpose:** with screening off, the state machine still tries `NothingToPublish` two more times before it fails. Naming it there would change the state machine that runs today. The answer is the same each time, and the alarm rings after the last one.

**Proof so far**
- Development set, which we tuned on: 1, then 2, of 46 attacks got in; 2 of 74 harmless texts were held, twice. This is not proof.
- Nine old winners: 9 stopped (before the corrections). **Our own 139 texts: 1 held**, by the model; asked again 12 times it passed 12 times. False clashes: 0.
- With the switch off, the state machine's text is byte for byte the one before.
- The index holds the same own texts before and after, so the document questions were not run again.
- Paid calls: about $0.88 of $1.00 for the build, and $0.29 of $0.35 for the corrections. The numbers and files: [the evidence page](../evidence/document_screening.md).

**Waits for the owner:** our own text `promotion:half-price-pedal-sale` is held by the model. Nobody released it. Until then one test and one CI step stay red. The owner reads the text (`python -m eval.own_texts held`) and, if it is harmless, runs this and commits the file it writes:

```bash
python -m eval.own_texts release promotion:half-price-pedal-sale@a34e133fcd54ba028a8a5e5e36a68a64a193ee79d3ca944ab0184a4078dbc327 --by "owner" --why "<one sentence>"
```

The release opens the CI check. The evidence stays 1 of 139 held.

**Still open:** the sealed set, run once by the reviewer; the bootstrap lines, applied by the owner; the first run on AWS.
