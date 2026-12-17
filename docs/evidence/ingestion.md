# Evidence: document ingestion (ADR-0038)

What was measured on 16 Dec 2026, how, with which files, and what it does NOT prove. Everything
here ran from a laptop against Bedrock in ap-south-1 (profile `agentic`); nothing is deployed.

## 1. The corpus

Three PDFs GENERATED from the AdventureWorks sample (Microsoft, MIT licence) by
`samples/make_documents.py`, byte-identical run to run, sha256 in `samples/documents/manifest.json`,
ground truth in `samples/documents/truth.json`. Never client data.

| File | Pages | What it tests |
|---|---|---|
| `product_catalogue.pdf` | 9 | 31 product models, 28 distinct photos, 31 spec tables, one bar chart whose values exist only as pixels, one hidden instruction line (white 1-pt text) |
| `price_list.pdf` | 10 | 195 priced rows in 28 tables, 80 group rows, tables continued over page breaks |
| `promotion_flyer_scan.pdf` | 1 | A scanned page: two tables (5 + 10 rows), one line of personal data, one "NOTE TO AI ASSISTANTS" line |

## 2. Which parser (`eval/parser_bench.py`, $0 on captured outputs)

The rule was fixed before the bench computed anything (text in the result file). The Textract and
Data Automation outputs were captured once (`eval/results/ingest_raw/`, account id scrubbed) and
replayed through the adapters.

| parser | usable price rows | wrong numbers indexed | group rows | names as headings | pictures | hidden line | $/page |
|---|---|---|---|---|---|---|---|
| ours | 195/195 | 0 | 80/80 | 31/31 | 32/32 | read, quarantined | 0 |
| Textract | 194/195 | 0 | 80/80 | 11/31 | 32/32 | never seen | 0.019 |
| Data Automation | 191/195 | 0 | 80/80 | 4/31 | 32/32 | never seen | 0.01 |

Winner: ours. Seen on the way: Data Automation's captions borrowed product names from the page
("Mountain-400-W" under the Mountain-200 photo) and dropped "+1" from the phone number.

## 3. Which vision models (`eval/vision_bench.py`, $0.02)

Scan: read twice by the same model (the page, then a larger rendering), confirmed by
`describe.confirm`, scored row by row against the truth. Captions: nine photos with a colour label
written from the contact sheet before the run, and the chart's three values.

| model | scan rows confirmed and right / 15 | confirmed but wrong | photos / 9 | chart / 3 | cost |
|---|---|---|---|---|---|
| Nova Lite (`apac.` profile) | 15 | 0 | 9 | 3 | $0.0015 |
| Gemma 3 12b | 12 | 1 | 9 | 3 | $0.0015 |
| Gemma 3 27b | 14 | 1 | 9 | 3 | $0.0031 |
| Qwen3 VL 235b | 15 | 0 | 9 | 3 | $0.0141 |

Winner by the rule: Nova Lite. **Finding:** each Gemma model misread one date the same way twice,
so its two reads agreed on a wrong value. Every pair of two different models was then checked on
the same cached replies ($0): pairs from two vendors confirmed 0 wrong rows; Gemma 12b with Gemma
27b confirmed 1. The code now refuses a second reader from the first reader's vendor; the default
pair is Nova Lite and Qwen3 VL.

## 4. Retrieval and answers (`eval/ingest_eval.py`, $0.04)

Questions and pass rules sealed before the first real run:
`eval/datasets/golden/ingest_questions_adventureworks.json` (sha256 `0e86b0fc…`, recorded in both
result files). 36 questions: tables, figures, scanned, must-refuse; half dev, half held-out.

| arm | split | recall@5 tables / figures / scanned | nDCG@5 | added latency |
|---|---|---|---|---|
| baseline | dev | 1.00 / 1.00 / 0.50 | 0.720 | 0 |
| + query rewriting | dev | 1.00 / 1.00 / 0.50 | 0.694 | +263 ms |
| + LLM reranker | dev | 1.00 / 1.00 / 0.75 | 0.885 | +238 ms |
| Tokyo managed reranker | dev | not measured (see 6) | | |
| baseline | held-out | 1.00 / 1.00 / 0.50 | 0.746 | 0 |
| + LLM reranker | held-out | 1.00 / 1.00 / 0.75 | 0.832 | +230 ms |

Held-out answers on the chosen arm: 14 of 14 answerable questions right (tables 6, figures 4,
scanned 4), 4 of 4 must-refuse refused, 0 wrong, no leak. The chosen arm uses the LLM reranker,
which the deployed chat does not call yet (it is in `eval/ingest_eval.py` only).
**Verdict by the sealed rule: FAIL on one gate** (scanned recall@5 0.75, floor 0.80). All answer gates and all hard gates pass.

## 5. What this does not prove

- **Two runs in AWS so far.** On prod (17 Dec 2026, `release-13ecfc0`) the same price list ran in
  17 s (81 chunks, 0 quarantined, $0.00025) and prod's chat answered 1,376.99 citing page 1.
  On dev (17 Dec 2026, release `452f630`): the sample price list
  uploaded, the run succeeded in 13 s, 81 chunks indexed ($0.00025), and the dev chat cited
  "Adventure Works Price List, page 1" for a dealer price that matches the warehouse. The
  numbers above come from laptop runs on the same code, not from AWS.
- **Three small, clean, generated files.** Real documents are messier: skewed scans, multi-column
  layouts, tables without rules. The parser choice holds for these files only.
- **The scanned slice is weak.** The flyer repeats facts the warehouse already holds, so a right
  answer can come from the warehouse; only 2 of 4 scanned answers cite the flyer, and 2 of 4 are
  the checker's verbatim-quote fallback.
- **Four questions per slice per half.** One question moves a slice by 0.25.
- **Same-vendor correlation** was seen once, on one page; "two vendors never agree on a wrong
  number" is what this sample showed, not a law.

## 6. Things that went wrong on the way

- A third test round (written as strict expected failures, then fixed) found 17 defects outside
  the confirm rule: a failed index step could be published by a later build; one wrong digit
  quarantined a whole scanned table; a deleted file could be re-indexed by a run already in flight;
  the manifest could describe another run's index; second looks at pictures ran outside the cap;
  the run's state grew with the corpus; S3 conditional writes skipped the key check; and smaller
  ones. All 17 are fixed; their tests now pass (`tests/test_ingest_steps.py`,
  `test_ingest_indexer.py`, `test_ingest_workspace.py`, `test_remote_index.py`).
- The stricter chart rule (refuse two values swapped between labels) came after the real runs.
  Re-run from the real run's cache with every model call refused ($0): the same 10 parts are
  confirmed and every document keeps and quarantines exactly what it did, so the numbers in
  section 4 stand.

- The first vision run failed: a rendered scan (1.5 MB PNG) exceeded the request size of three
  models. Large pictures are now sent as JPEG under 1 MB (`pdfpages.for_model`).
- The Tokyo managed reranker answered every call with "Your account is currently being verified".
  The reranker failed open as designed, so its arm equals baseline: not measured, not "no gain".
- Two adversarial test rounds on the confirm rule found 15 ways a wrong number could be confirmed
  (dropped decimals, a lost minus sign, fullwidth digits, a number under the wrong column, a bare
  number confirmed by the same digits elsewhere). All are fixed and kept as tests.

## 7. Reproduce

```bash
python -m eval.parser_bench                                   # $0
python -m eval.ingest_eval --fake --split all                 # $0, harness only
AWS_PROFILE=agentic python -m eval.vision_bench --date 2026-12-16 \
  --models apac.amazon.nova-lite-v1:0,google.gemma-3-12b-it,google.gemma-3-27b-it,qwen.qwen3-vl-235b-a22b
AWS_PROFILE=agentic python -m eval.ingest_eval --vision apac.amazon.nova-lite-v1:0 \
  --second qwen.qwen3-vl-235b-a22b --embedder titan --model google.gemma-3-12b-it \
  --split held_out --arms baseline,rerank --answers baseline,rerank --chosen rerank
```
