# Runbook: the fine-tuning experiment

Part A (steps 1–3) gets a first data set with no person: bronze. Part B (steps 4–6) is the
review replay: a person reviews past months at the gate. Part C (steps 7–10) builds the data,
runs the arms and reads the gate. Part D (steps 11–15) is the one optional paid step: train
Nova Micro, measure it, decide. Part E (step 16) cleans up.
Why it is built this way: `docs/adr/0027-fine-tuning-gate.md`.

```mermaid
flowchart LR
    A[A: bronze drafts] --> C[C: data set, arms, gate]
    B[B: review past months at the gate] --> C
    C -- G1 and G2 say train --> D[D: train Nova Micro, measure FT]
    D --> E[E: clean up]
```

| Step | Runs on | Cost (estimate) |
|---|---|---|
| 1–2 | this machine, fakes | $0 |
| 3 bronze | Bedrock, Mumbai | about $0.27, capped at $0.50 |
| 4–6 review replay | Bedrock, Mumbai | about $0.09, capped at $0.05 a report |
| 7–8, 10–11 | this machine | $0 |
| 9 arms B0–B3 | Bedrock, Mumbai | about $0.15, capped at $0.50 |
| 12–15 training, FT | Bedrock, us-east-1 | about $0.20 to $0.40 to train, $1.95 a month while the model is kept, under $0.10 for the FT calls |

**Every cost here is an estimate**, from token counts at list price. Bronze and the arms were
run on 6 Dec 2026 and cost what the table says (see Evidence). Nova Micro's prices were read on
6 Dec 2026 from the AWS Price List API (us-east-1): training $0.001 per 1,000 tokens, $1.95 a
month to keep a custom model, calls $0.035 in and $0.14 out per 1M tokens. They are in
`finetuning/section_writer/config.py` with that date; read them again before a paid run.

**Shell:** Git Bash on Windows, from the repo root. Set these once per window:

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8
PY=.venv/Scripts/python.exe   # this repo's virtual environment
mkdir -p .finetune
```

`.finetune/` is in `.gitignore`. Copy what you want to keep as evidence into `eval/results/`.

## Part A: a first data set with no person (bronze)

1. **Check the code offline.**
   ```bash
   $PY -m pytest -q -p no:cacheprovider tests/test_finetune_capture.py tests/test_finetuning.py
   ```
   You should see `83 passed` (fewer if the AdventureWorks sample is missing: those skip).
   Cost: $0.

2. **Rehearse bronze with the fake model.**
   ```bash
   $PY -m finetuning.section_writer.bronze --provider fake --max-usd 0 --out .finetune/bronze_fake.jsonl
   ```
   You should see 30 lines, one per report (23 monthly, 7 quarterly), each like
   `2012-01 monthly-business-review    period 2012-01  6/7 sections kept  $0.00000`, then
   `bronze: 166 sections from 30 reports`. The 7th section, the forecast, is not drafted: no
   forecast store for that month (it must not see the future). The quarterly report runs once
   per quarter, in the first month whose data shows that quarter (`period 2012-03` = Q1 2012).
   Cost: $0.

3. **Bronze with the strong model.** DeepSeek V3.2, in Mumbai, the review's "strong model".
   ```bash
   $PY -m finetuning.section_writer.bronze --provider bedrock-converse --model deepseek.v3.2 \
       --max-usd 0.50 --out .finetune/bronze.jsonl
   ```
   You should see the same 30 lines with real costs, and at the end
   `cost: $0.2... estimated (list price, from token counts)`. A section the checks rejected
   twice is not kept, so some lines say `5/7`. Cost: about $0.27 (estimate); the run stops at
   $0.50 whatever happens.

   *Optional, forecast sections.* Build one forecast store per month (local, needs the
   `[forecast]` extra, a few minutes each, $0):
   `$PY -m forecasting.pipeline --db samples/adventureworks.sqlite --as-of 2012-06 --models baselines --no-track --out .finetune/fs/2012-06`,
   then add `--forecast-store ".finetune/fs/{month}/forecast_store.sqlite"` to step 3. Early
   months may have too little history; their forecast section is then "not drafted". Not
   tried yet.

## Part B: review past months at the gate (the person's part)

The web page always reports the newest month. To review a past month, run the report from the
command line on an as-of copy of the data. One reviewer; 2 to 3 minutes a section; 6 to 8 hours
in all, over several weeks (estimate). Keep the reviews in the cloud table:

```bash
export STATE_STORE=dynamodb://aref-dev-state LLM_PROVIDER=bedrock-converse
```

4. **Run one month to the gate.**
   ```bash
   M=2012-01
   $PY -m finetuning.section_writer.asof --month $M --out .finetune/asof/$M.sqlite
   $PY -m agentic_reporting.run --skill monthly-business-review --db .finetune/asof/$M.sqlite \
       --thread mbr-$M --forecast-store .finetune/no-store.sqlite --max-usd 0.05 --user reviewer
   $PY -m agentic_reporting.run --resume --thread mbr-$M --drafts-out .finetune/drafts/$M
   ```
   You should see the period each report would cover on this copy, then
   `PAUSED thread=mbr-2012-01 (publish?)`, a preview path, then one file per section under
   `.finetune/drafts/2012-01/`. For the quarterly report, use
   `--skill quarterly-business-review --thread qbr-$M` only in these months (the first copy
   that shows each new quarter): 2012-04, 2012-06, 2012-10, 2013-01, 2013-04, 2013-06, 2013-10.
   Cost: about $0.003 a report (estimate), capped at $0.05.

5. **Review and decide.** Read the preview page. If a section is fine, leave it. If not, edit
   its file and name one reason: `wrong_emphasis`, `wording`, `hedging`, `too_long`,
   `missing_point`.
   ```bash
   $PY -m agentic_reporting.run --resume --thread mbr-$M --decision approve --role approver \
       --user reviewer --edit headline .finetune/drafts/$M/headline.txt too_long
   ```
   (Repeat `--edit` for each changed section; no `--edit` = approved unchanged.)
   You should see `PUBLISHED ...`. If an edit has a number that is not in the section's
   facts, you see `REFUSED ... these numbers are not in the section's facts` and nothing
   changes: fix the file and run it again. Cost: $0.

6. **Repeat 4–5 for every month, then export.**
   ```bash
   $PY -m agentic_reporting.reviews list --store $STATE_STORE
   $PY -m agentic_reporting.reviews export --store $STATE_STORE --out .finetune/reviews.jsonl
   aws s3 cp .finetune/reviews.jsonl s3://aref-dev-artifacts-<account>/finetune/reviews.jsonl
   ```
   You should see one line per reviewed report (`2012-01 monthly-business-review approved by reviewer 2 of 7 edited ...`),
   then `wrote N section rows`. Cost: $0 (S3: about nothing).

## Part C: build the data, run the arms, read the gate

7. **Build the data set.**
   ```bash
   $PY -m finetuning.section_writer.build_dataset --reviews .finetune/reviews.jsonl \
       --bronze-file .finetune/bronze.jsonl --bronze train --out .finetune/data
   ```
   You should see `train N (gold, silver, bronze)` and `test N`, the months of each, and
   `dropped N:` with a reason for each kind. Bronze is shown apart: it never counts as
   reviewed. Before any review exists, use `--bronze all` to rehearse the next steps.
   Cost: $0.

8. **Read G1 (enough data?).**
   ```bash
   $PY -m finetuning.section_writer.gate --manifest .finetune/data/manifest.json
   ```
   You should see three `G1` lines. If one says `FAIL`, keep reviewing (Part B); do not train.
   Cost: $0.

9. **Run the arms B0 to B3.** Read `.finetune/data/style_rules.md` first: it is B1's rules,
   written from the train months' edits. You may edit it; its hash goes into the results.
   ```bash
   $PY -m finetuning.section_writer.evaluate --examples .finetune/data/examples.jsonl \
       --provider bedrock-converse --max-usd 0.50 --out .finetune/results.json
   ```
   You should see one line per arm: `B0  bedrock-converse/google.gemma-3-12b-it  dist 0.3...
   unchanged 0.4...  first-pass 0.9...`, and `FT  skipped: no --ft-model given`.
   Cost: about $0.15 (estimate), capped at $0.50.

10. **Read G2 (is there headroom?).**
    ```bash
    $PY -m finetuning.section_writer.gate --manifest .finetune/data/manifest.json --results .finetune/results.json
    ```
    You should see the G2 line and `Training: train` or `Training: train once for the record`.
    G3 says `FAIL ... FT was not measured`: expected before Part D. If you stop here, the
    answer is "ship B2". Cost: $0.

11. **Dry-run the training job.**
    ```bash
    $PY -m finetuning.section_writer.train_job --data .finetune/data/train.jsonl
    ```
    You should see `looks valid for Nova Micro fine-tuning`, the request JSON, the token count,
    `cost: about $0.18 to train (estimate, 182,194 tokens x $0.001/1K), plus $1.95 a month to
    keep the model` (for the 96 bronze lines) and `DRY RUN: nothing was sent`. The prices are
    in `finetuning/section_writer/config.py` with the day they were read. To read them again:
    `aws pricing get-products --region us-east-1 --service-code AmazonBedrock --filters Type=TERM_MATCH,Field=regionCode,Value=us-east-1`
    and look for the usage types that start with `USE1-NovaMicro-`. Cost: $0.

## Part D: the one optional paid step (us-east-1)

Nova Micro can be fine-tuned only in us-east-1, so this part leaves Mumbai on purpose. Your
admin profile can do it; the GitHub deploy role cannot (it is held to Mumbai). If Bedrock says
you have no access to Nova Micro, turn it on under **Model access** in the us-east-1 console.

12. **A bucket and a role, once.**
    ```bash
    export AWS_REGION=us-east-1
    ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
    BUCKET=aref-finetune-$ACCOUNT
    aws s3 mb s3://$BUCKET --region us-east-1
    cat > .finetune/trust.json <<EOF
    {"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
      "Principal": {"Service": "bedrock.amazonaws.com"}, "Action": "sts:AssumeRole",
      "Condition": {"StringEquals": {"aws:SourceAccount": "$ACCOUNT"},
        "ArnEquals": {"aws:SourceArn": "arn:aws:bedrock:us-east-1:$ACCOUNT:model-customization-job/*"}}}]}
    EOF
    cat > .finetune/s3.json <<EOF
    {"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
      "Resource": ["arn:aws:s3:::$BUCKET", "arn:aws:s3:::$BUCKET/*"]}]}
    EOF
    aws iam create-role --role-name aref-finetune --assume-role-policy-document file://.finetune/trust.json \
        --tags Key=project,Value=agentic-ref
    aws iam put-role-policy --role-name aref-finetune --policy-name s3 --policy-document file://.finetune/s3.json
    aws s3 cp .finetune/data/train.jsonl s3://$BUCKET/finetune/train.jsonl
    ```
    You should see `make_bucket`, the role's JSON, and `upload: ...`. The policies follow
    https://docs.aws.amazon.com/bedrock/latest/userguide/model-customization-iam-role.html.
    Cost: $0 (S3: about nothing).

13. **Submit the job.** Only when G1 passed and you chose to train.
    ```bash
    $PY -m finetuning.section_writer.train_job --data .finetune/data/train.jsonl \
        --train-s3 s3://$BUCKET/finetune/train.jsonl --output-s3 s3://$BUCKET/finetune/out/ \
        --role-arn arn:aws:iam::$ACCOUNT:role/aref-finetune --submit
    aws bedrock get-model-customization-job --job-identifier <job ARN> --query status
    ```
    You should see `submitted: arn:aws:bedrock:us-east-1:...:model-customization-job/...`, then
    `"InProgress"`, and after a while (an hour or more, estimate) `"Completed"`.
    Cost: training tokens x the training price (step 11 prints it); the review estimates
    "a few dollars at most" for about 150 examples. Then about $2 a month to keep the model
    (estimate).

14. **Deploy it on demand and measure FT.**
    ```bash
    MODEL_ARN=$(aws bedrock get-model-customization-job --job-identifier <job ARN> --query outputModelArn --output text)
    aws bedrock create-custom-model-deployment --model-deployment-name aref-section-writer \
        --model-arn $MODEL_ARN --tags key=project,value=agentic-ref
    aws bedrock get-custom-model-deployment --custom-model-deployment-identifier aref-section-writer --query status
    export AWS_REGION=ap-south-1
    $PY -m finetuning.section_writer.evaluate --examples .finetune/data/examples.jsonl --provider bedrock-converse \
        --ft-model <deployment ARN> --ft-price-in 0.035 --ft-price-out 0.14 \
        --golden --max-usd 0.50 --out .finetune/results.json
    ```
    The prices are base Nova Micro's on-demand prices, USD per 1M tokens: AWS prices a custom
    Nova model on demand the same as the base model, and the Price List API's `custom-model`
    rows show the same figures (read 6 Dec 2026). You should see
    `"Active"`, then five arm lines and `B0  golden reports: 0 unverified numbers`,
    `FT  golden reports: N unverified numbers`. On-demand deployment has no idle charge (review
    D5). Cost: about $0.13 for all five arms (6 Dec 2026), capped at $0.50.

    **Then the control: the same model, untuned.** Without it you cannot say the gain came from
    training rather than from Nova Micro itself. It is asked exactly as FT is.
    ```bash
    $PY -m finetuning.section_writer.evaluate --examples .finetune/data/examples.jsonl --provider bedrock-converse         --arms FT --ft-model us.amazon.nova-micro-v1:0 --ft-price-in 0.035 --ft-price-out 0.14         --golden --max-usd 0.10 --out .finetune/results_base_nova.json
    ```
    You should see one `FT` line for the untuned model. Cost: under $0.01.

15. **Read the gate and write the result down.**
    ```bash
    $PY -m finetuning.section_writer.gate --manifest .finetune/data/manifest.json --results .finetune/results.json
    cp .finetune/results.json eval/results/finetune_$(date +%Y-%m-%d).json
    ```
    You should see eight PASS / FAIL lines and `Decision: ship FT (FT promoted)` or
    `Decision: ship B2 (FT not promoted)`. Either is a result: copy the lines into the
    Evidence table and add one line to ADR-0027's status. Cost: $0.

## Part E: clean up

16. **Stop the monthly storage charge** once the result is written down.
    ```bash
    export AWS_REGION=us-east-1
    DEP=$(aws bedrock list-custom-model-deployments --query "modelDeploymentSummaries[?customModelDeploymentName=='aref-section-writer'].customModelDeploymentArn" --output text)
    aws bedrock delete-custom-model-deployment --custom-model-deployment-identifier "$DEP"
    aws bedrock list-custom-model-deployments --query "length(modelDeploymentSummaries)"   # wait for 0
    MODEL=$(aws bedrock list-custom-models --name-contains aref-section-writer --query "modelSummaries[0].modelArn" --output text)
    aws bedrock delete-custom-model --model-identifier "$MODEL"
    aws s3 rm s3://$BUCKET --recursive && aws s3 rb s3://$BUCKET
    aws iam delete-role-policy --role-name aref-finetune --policy-name s3
    aws iam delete-role --role-name aref-finetune
    ```
    You should see no error. Delete by ARN: deleting the deployment by its name says "not
    found" (6 Dec 2026). The model cannot be deleted while a deployment still points at it, so
    wait until the count is 0. Deleting the deployment does not delete the model; the last line
    does. Cost: $0, and the storage charge stops.

## Evidence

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
