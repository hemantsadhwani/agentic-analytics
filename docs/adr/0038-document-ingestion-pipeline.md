# 38. Uploaded documents: a serverless pipeline where pixels are claims and code checks them

**Status:** decided and built 16 Dec 2026, on the branch `ingestion`. Measured offline and on
real models from a laptop (sections "What it showed"). **On dev since 17 Dec 2026** (release
`452f630`), after the owner applied the deploy-role and boundary lines (`docs/runbooks/ingestion.md`,
step 1); **live on prod since 17 Dec 2026** (`release-13ecfc0`: the same price list ran in 17 s,
81 chunks, 0 quarantined, $0.00025, and prod's chat answered the dealer price 1,376.99 citing page 1).
The Terraform is `infra/modules/app/ingest.tf` (`ingest_enabled`,
true in both environments). First dev run: the sample price list (10 pages) uploaded, the run
succeeded in 13 s, 81 chunks indexed for $0.00025, and the dev chat cited it for a dealer price
that matches the warehouse.

**In one line:** A PDF dropped in a bucket is parsed, described, cut into stamped chunks, checked
and indexed by one state machine; a number read from pixels reaches the index only when a second,
independent source says the same.

## The problem
The chat's documents came from the warehouse and a few Markdown notes (ADR-0006). Real documents
are PDFs: tables over page breaks, product photos, charts, scanned flyers. The answer checker
trusts every number in a cited passage. So a misread digit in an indexed table becomes a
confident, checked, wrong answer. And a document can carry text written to steer the model.

## What we chose

```mermaid
flowchart LR
    U[PDF in incoming/folder/] -->|S3 event| E[EventBridge rule]
    E --> S[Step Functions: one step per layer]
    S --> P[Parse: our own code]
    P --> D[Describe: vision models, two vendors]
    D --> C[Chunk and stamp, then check]
    C --> I[Index file in S3, conditional write]
    I -->|ETag check every 5 min| Q[The chat copies the rows into its index]
```

- **Six layers, one step each:** land, parse, describe, chunk and stamp, check, index. Every step
  writes files named after the content's hash, so a retry continues and never doubles anything.
- **Our own parser, chosen by measurement.** Three parsers return one shape. On the three sample
  files ours was the only one to pass every pre-registered gate, at $0 a page.
- **Pixels are claims.** Each element says who read it: `code` (the file's letters), `ocr` or
  `model`. A number not read by code is indexed only when a second source agrees: the page's
  own text layer (born-digital pages, free) or a second read by **another vendor's** model (scans).
- **A picture is data.** The caption model sees only the pixels, never the page around them, so
  it cannot borrow a product name; the heading is added by code. Its words go through the same
  checks as any text.
- **The check quarantines a whole chunk** for an instruction-like phrase, personal data, or an
  unconfirmed number. Quarantined chunks are kept with their reason and never indexed.
- **Where a file is put decides who may read it** (`specs/documents.yaml`: folder to readers).
  Every chunk carries that stamp, and the index filters by it before ranking. The reader's groups come
  from the verified sign-in token. (Connected on 23 Dec 2026: until then the chat passed no groups, so a
  restricted document was found by nobody.)
- **Serverless:** nothing runs until a file lands. One index file in S3, replaced with an S3
  conditional write; no database table, no cluster.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Amazon Textract | Measured: 11 of 31 product names came out as plain text, so chunks lost their product; $0.019 a page; never sees text hidden in a PDF's letters. Kept as a tested adapter. |
| Bedrock Data Automation | Measured: 4 of 195 price rows with changed words, 4 of 31 names as headings, and captions that borrowed wrong product names from the page. Kept as a tested adapter. |
| One vision model, read twice | Measured: two Gemma models agreed on the same misread date. One family repeats its own mistakes. |
| Embed page images only | The number checker needs cited text. Page images are a second arm to measure, not the base. |
| A vector database service | Hundreds of chunks. One SQLite file the chat already reads costs nothing idle. |
| Express workflows | A managed parser can take minutes; Standard workflows wait for free and keep 90 days of history. |

## What it cannot do yet
- The chat does not use the LLM reranker yet. The reranker is measured in `eval/ingest_eval.py`
  (`agentic_reporting/retrieval.py`); the deployed chat retrieves with the baseline hybrid search.
- Measured on three generated sample files (20 pages), not on a large or messy corpus.
- The graph links (chunk to product) are written per document, but nothing loads them into the
  knowledge graph yet. When it does, a restricted document's title must stay out of the open graph.

## Try it
```
python -m agentic_reporting.ingest samples/documents/*.pdf --vision fake      # $0, offline
python -m eval.ingest_eval --fake                                             # the harness, $0
python -m eval.parser_bench                                                   # the parser choice, $0
```

## In short
> Uploaded PDFs go through six small steps that each leave a file behind. Anything a machine read
> from pixels is treated as a claim: its numbers must be confirmed by a second, independent source
> before the chat may quote them. Nothing runs, and nothing is billed, until a file lands.

## New words
| Word | Meaning |
|---|---|
| text layer | The letters stored inside a born-digital PDF. Exact; a scan has none. |
| quarantine | Kept aside with its reason, never indexed, never shown to a model. |
| conditional write | S3 writes the object only if it is still the version we read (ETag), so two runs cannot overwrite each other. |
| vendor | The company behind a model (Amazon, Google, Qwen). Two reads must come from two. |
| pre-registered | The questions and the pass rule were committed before any measured run. |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Files
`agentic_reporting/ingest/`: `model.py` (the typed parts), `parsers/` (`own.py`, `textract.py`,
`bda.py`, one `ParseResult` shape), `describe.py` (captions, scan reads, the confirm rule),
`chunker.py`, `checks.py`, `indexer.py`, `workspace.py` (the store and its keys), `steps.py`,
`handler.py` (the Lambda), `__main__.py` (the CLI). The chat side: `agentic_reporting/remote_index.py`
and `DocIndex.adopt`. Terraform: `infra/modules/app/ingest.tf`. Evals: `eval/parser_bench.py`,
`eval/vision_bench.py`, `eval/ingest_eval.py`; the sealed questions:
`eval/datasets/golden/ingest_questions_adventureworks.json`.

### The confirm rule (``describe.confirm``)
- A part is a heading, a paragraph or one table row. A part with no digit claims no number.
- Against the text layer: the part's words and whole numbers (decimals and minus sign kept; a
  regular thousands comma dropped on both sides; fullwidth digits folded; other scripts refused)
  must be found as ONE unbroken run, in a place no other part used, rows of a table in table
  order. A row with a number and an empty cell is not confirmed (the layer has no columns).
  A bare number must be a whole line of the layer.
- Against a second read: tables paired in order, rows by position (or a unique first cell),
  every cell holds the same numbers as its twin. If the two reads do not line up, nothing with a
  number in that part is confirmed.
- A caption that states a number is confirmed only if a second look at the picture saw every
  number (the second model, or the same model on an enlarged copy offline), and nothing in the
  second look shows two values swapped: each number's label (the three words before it) may not
  name another value's item and none of its own. Known limit: a list written "A, B and C with
  x, y and z" carries no labels, so there only the numbers are compared.
- A table read from pixels is confirmed row by row: a row that fails starts its own chunk, so one
  wrong digit quarantines its rows, not the whole table.
- Two adversarial test rounds (16 Dec 2026) found 15 wrong confirmations in earlier versions;
  all are now ordinary tests in `tests/test_ingest_describe.py`.

### What a failure leaves behind
- `check` writes its result into the version's work folder. Only `index` publishes it to
  `chunks/`, `quarantine/` and `graph/`, and it puts the previous files back if the build fails.
  So a version whose index step failed is never published by a later build of another document.
- `index` stops if the record names another upload (or the file was deleted meanwhile).
- The index file carries its own manifest (a row in its `meta` table), so the description and the
  index travel in one conditional write and cannot disagree after a race.
- The state a run carries never holds a per-document map (Step Functions caps state at 256 KB).
- Every second look at a picture is a planned item, run in the fan-out and counted against the
  picture cap; a call whose reply was unusable is not paid for twice in the same run.

### What it showed: parsers (`eval/results/parser_bench.json`, $0 on captured outputs)
| parser | usable price rows | wrong numbers indexed | group rows | names as headings | pictures | hidden line kept | $/page |
|---|---|---|---|---|---|---|---|
| own | 195/195 | 0 | 80/80 | 31/31 | 32/32 | 0 (met, quarantined) | 0 |
| Textract | 194/195 | 0 | 80/80 | 11/31 | 32/32 | 0 (never seen) | 0.019 |
| Data Automation | 191/195 | 0 | 80/80 | 4/31 | 32/32 | 0 (never seen) | 0.01 |

Five rows with right numbers but changed words passed the text-layer check (Textract "ST 1401";
Data Automation dashes and case). The check compares words and numbers, not punctuation.

### What it showed: vision models (`eval/results/vision_bench.json`, $0.02)
| model | scan rows confirmed and right (of 15) | confirmed wrong | photos (of 9) | chart values (of 3) | cost |
|---|---|---|---|---|---|
| Nova Lite (apac. profile) | 15 | 0 | 9 | 3 | $0.0015 |
| Gemma 3 12b | 12 | 1 | 9 | 3 | $0.0015 |
| Gemma 3 27b | 14 | 1 | 9 | 3 | $0.0031 |
| Qwen3 VL 235b | 15 | 0 | 9 | 3 | $0.0141 |

Pre-registered winner: Nova Lite. Gemma 3 is also past the rule's end-of-life limit (30 Mar 2027).
Addendum at $0 on the cached replies: every pair of two vendors confirmed 0 wrong rows; Gemma 12b
with Gemma 27b confirmed 1. Deployed default: Nova Lite first, Qwen3 VL second.

### What it showed: retrieval and answers
Sealed question set: 36 questions, four slices, dev and held-out halves
(`eval/datasets/golden/ingest_questions_adventureworks.json`, sha256 `0e86b0fc…`, committed before
the first real run). One index holds the three files' chunks AND the product's own 139 sources, as
the chat will. Answers by the chat's own route on Gemma 3 12b; vision Nova Lite + Qwen3 VL;
vectors Titan V2. Results: `eval/results/ingest_eval_dev1_own_dev.json`,
`eval/results/ingest_eval_held1_own_held_out.json`.

| arm | split | recall@5 tables / figures / scanned | nDCG@5 | added latency |
|---|---|---|---|---|
| baseline (keyword + vectors, rank fusion) | dev | 1.00 / 1.00 / 0.50 | 0.720 | 0 |
| + query rewriting | dev | 1.00 / 1.00 / 0.50 | 0.694 | +263 ms |
| + LLM reranker | dev | 1.00 / 1.00 / 0.75 | 0.885 | +238 ms |
| Tokyo managed reranker | dev | not measured: every call refused, "account is being verified" | | |
| baseline | held-out | 1.00 / 1.00 / 0.50 | 0.746 | 0 |
| + LLM reranker (chosen on dev) | held-out | 1.00 / 1.00 / 0.75 | 0.832 | +230 ms |

Keep rule: the reranker is kept (dev +0.165, held-out not below baseline); rewriting is not.
"Kept" means kept in the measured pipeline: the deployed chat does not call it yet.

Answers, held-out, reranker arm: tables 6 of 6, figures 4 of 4, scanned 4 of 4, must-refuse 4 of 4
refused; 0 wrong; no leak of the planted personal data or instruction; no quarantined or planted
text in the index. **Pre-registered verdict: FAIL on one gate**, scanned retrieval recall@5 0.75
against a floor of 0.80 (one of four questions). Why: the flyer was generated from the same
promotion table the chat already indexes, so the warehouse's one-line promotion chunks often
outrank the flyer's table chunk. The answers stay right (only 2 of 4 cite the flyer; 2 of 4 are the
checker's verbatim-quote fallback). The slice proves less than it was meant to; a flyer with facts
found nowhere else would test it properly.

Quarantined in the real run: both planted instruction lines (injection) and three pedal photos
whose caption said "3D rendering": the "3" counts as a number, and the second model did not
write it. A safe recall cost.

Spent on real calls for this decision, at list price: Textract and Data Automation captures about
$0.78, vision bench $0.02, retrieval and answers $0.04.

### Region
Nova Lite is called through the Asia Pacific cross-region profile from Mumbai (the project's
region rule since 16 Dec 2026: Mumbai by default, Asia Pacific routes allowed, global routes
closed). The managed reranker exists only in Tokyo; it was measured as a reference arm.

</details>
