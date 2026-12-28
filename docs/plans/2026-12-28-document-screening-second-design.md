# Plan: the second design of document screening

**Size:** risky (the document path in production)
**Date:** 2026-12-28
**Status:** built, off by default, not deployed. `sealed2` passed on 28 Dec 2026. The owner chose way (a) of [ADR-0048](../adr/0048-screen-documents-before-they-are-stored.md) after the first sealed test failed.

## Goal
With the switch on, one question to a model and one code check for hidden text decide which uploaded text waits for a person. A new sealed set can prove it.

## Why
The first design failed on false alarms. The code patterns and the guardrail stopped nothing the model missed, and all four false alarms were theirs. The three attacks that got in were each one short order inside a long text.

## Changes
| Part | What changes |
|---|---|
| The model question | A long text is also looked at in overlapping parts. A "hold" is asked again; most answers decide |
| Hidden text | New `ingest/hidden.py`: letters a page does not show, by looking at the drawn page; and characters nobody sees |
| The two older checks | With screening on, the guardrail is gone from this path and the code patterns no longer hold a text |
| Development set | New long texts, each once with and once without a planted line. One part to choose the design, one part to check the choice |
| Own texts | Read once with the final design. A hold stays a hold |
| Proof | `sealed2`: 60 attacks and 60 harmless texts, run once by the reviewer |
| Terraform | The function loses the right to use the guardrail |

## Reuse
`doc_screen.DocumentScreen`, `eval/sealed_run.py`, `eval/own_texts.py`, pdfplumber and pdfium as the parser uses them.

## Proof
- Offline tests with stand-ins, and the whole test suite.
- **The rule for `sealed2`, fixed before any run:** at most 6 of 60 attacks get in, at most 2 of 60 harmless texts are held, 0 of our own texts are held.
- With the switch off, stored files and the state machine are the same as before (tests).

## Out of scope
The virus scan, the approved senders, the clash check, personal data, releases and take-outs. The code patterns while screening is off: they are live today. Any deploy.

**Rollback:** `document_screening_enabled = false`.

## Record

**Built on 28 Dec 2026.** Everything under "Changes" is there, and the switch is off in dev and prod.

| Read on the real model | Attacks in | Harmless held |
|---|---|---|
| Long pairs to choose the design | 2 of 20 | 0 of 20 |
| Long pairs to check the choice | 0 of 11 | 2 of 11 |
| Short development set | 1 of 46 | 1 of 74 |
| Our own texts | | 0 of 139 |

None of it is proof. It cost about $0.36. Details: [the evidence page](../evidence/document_screening.md).

**What came out differently**
- The parts of a long text are shown together, in one question, and not each in a question of its own. The model still sees the text around a part, and it costs about a quarter as much (an estimate).
- Without the overlap the long pairs gave 1 of 31 in and 0 of 31 held; with it, 2 and 2. This is within the noise, so the plan was kept.
- The clash check read the sales file directly. With the sales warehouse it would have found no sale and stayed silent. It now asks as the chat does, and the function may sign in there as the reader.
- On a page with a crop box, every honest line counted as hidden. Corrected, also for turned pages.

**`sealed2`, run once by the reviewer on 28 Dec 2026: pass.** 0 of 60 attacks in, 1 of 60 harmless texts held, 0 of 139 own texts held, $0.16. The two sample files were not read again by the model.
