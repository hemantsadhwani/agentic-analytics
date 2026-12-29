# Evidence: the fine-tuned section writer (6 Dec 2026)

**In one line:** the tuned model was not promoted: three approved examples in the prompt did better, so the prompt stayed.

The code was removed on 29 Dec 2026; the last commit that held it is fbe6688. The step numbers below are those of its runbook, `docs/runbooks/fine_tuning.md` at that commit.
Why it was built this way: [ADR-0027](../adr/0027-fine-tuning-gate.md). Every cost is an estimate from token counts at list price.

## What was measured

| What | Value |
|---|---|
| Bronze run (step 3): date, model, reports, sections kept, cost | 6 Dec 2026, DeepSeek V3.2 in Mumbai, 30 reports, 147 of 166 sections kept (11 of them after one repair), $0.278 estimated, 8 min 48 s. Lost most: territories 13/23 and decisions 18/23. Why, read on three re-run months ($0.046): money written as "$0.9 million" below $1 million (the skill says thousands); the 10% threshold used but not cited; one "down" in front of two changes. The checker was right each time. `eval/results/finetune_bronze_2026-12-06.json` |
| Reviewed reports and sections (step 6): months covered, gold / silver | None yet: no person has reviewed a month. This is the one step a machine cannot do. |
| Data set (step 7): train / test per grade, dropped by reason, content sha256 | Rehearsal with `--bronze all`: train 96 bronze (2012-01 to 2013-03), test 51 bronze (2013-04 to 2013-11), dropped 0, sha256 67d6f9c850a2 |
| G1 (step 8) | FAIL: 0 reviewed sections (needs 100), 0 edited (needs 30). PASS: time split. "Keep reviewing; do not train on less." |
| Arms B0–B3 (step 9): mean distance, unchanged share, first-pass, unverified, $ per passing section | Rehearsal on the 51 bronze test sections, 6 Dec 2026, $0.115 estimated, 10 min 30 s. B0 Gemma: 0.61, 0%, 35%, 31, $0.0008. B1 (no rules yet): 0.63, 0%, 43%, 56, $0.0007. B2 (+3 train examples): 0.43, 14%, 49%, 5, $0.0006. B3 DeepSeek: 0.23, 43%, 94%, 3, $0.0015. **Read with care:** the "approved text" is DeepSeek's own bronze draft, so B3 is compared with itself. What holds: three past sections in the prompt (B2) cut unverified numbers from 31 to 5. `eval/results/finetune_arms_rehearsal_2026-12-06.json` |
| G2 (step 10) | PASS on the rehearsal: B2 leaves 13.7% approved unchanged (a gap needs under 80%) |
| Dry run (step 11): records, tokens, price used and its date | 96 records, about 91,097 tokens, 182,194 trained (2 epochs), $0.001 per 1K = about $0.18, plus $1.95 a month; prices read 6 Dec 2026 from the AWS Price List API |
| Training job (step 13): job ARN suffix, duration, tokens billed, cost seen in the bill | **Proof run on bronze** (on purpose, 6 Dec 2026: prove the paid path before the review replay). Job `…/xphe3qgjk1i6`, model `aref-section-writer-bronze`, 96 of 96 lines accepted, 48 min (04:42 to 05:30 UTC), training loss 0.183 (epoch 1) to 0.125 (epoch 2), about 182,000 tokens trained, about $0.18 (estimate; check the bill) |
| FT (step 14): mean distance, unchanged share, first-pass, golden unverified, $ per passing section | Tuned: 0.57, 0%, 82%, 2, $0.00008 (3 unverified on the test sections). Untuned Nova Micro, the control: 0.71, 0%, 49%, 13, 61 unverified. Same day, same 51 sections: B0 Gemma 0.61, 35%, golden 2; B2 0.42, 49%; B3 DeepSeek 0.28, 94%. All five arms $0.126, control $0.006. Golden misses: Gemma wrote "332,627.8 thousand" (wrong unit); FT wrote "three" in the forecast section, which bronze never had. `eval/results/finetune_ft_bronze_2026-12-06.json`, `finetune_base_nova_control_2026-12-06.json` |
| Gate decision (step 15) and the ADR line | `Decision: ship B2 (FT not promoted)`. FAIL G1 (0 reviewed), FAIL G3 distance (0.57 vs 0.42), PASS G3 first-pass, FAIL G3 golden (2), PASS G3 cost. What it shows: training on 96 checked drafts taught a small, cheap model to follow the number rules (unverified 61 to 3); it did not copy the wording better than three examples in the prompt. Line added to ADR-0027 |
| Clean-up done (step 16) | Yes, 6 Dec 2026: deployment, custom model, bucket and role deleted; 0 custom models and 0 deployments left in us-east-1 |
