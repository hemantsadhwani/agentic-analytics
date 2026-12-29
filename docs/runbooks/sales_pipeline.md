# Runbook: the sales data pipeline (ADR-0047)

How to switch it on, send a file, read the result, and what to do when a run stops. On dev since
28 Dec 2026, live on prod since 29 Dec 2026 ([the record](prod_and_deploys.md#record-the-move-of-29-dec-2026)).
Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`. The live site does not read the Glue tables: it reads the copy in
Aurora DSQL (last section).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before switching on: the owner applies

Applied: the pipeline runs on dev and on prod. Without it the deploy role may not touch Glue or Athena. One managed policy lets it, and only for this product's names:

- `infra/bootstrap/sales_policy.json.tftpl`: make, change and delete the databases `aref_dev_sales_*` and
  `aref_prod_sales_*`, their tables, and the workgroups `aref-dev-sales` and `aref-prod-sales`. No right to run a query.
- `infra/bootstrap/oidc.tf`: the policy `aref-deploy-sales` and its attachment to `aref-deploy`.

Apply the bootstrap by hand, never from a workflow.

**The bootstrap files carry the rights of five features at once** (sales pipeline, long investigations,
secrets, sales warehouse, document screening). One plan shows all that is not applied yet: at most **8 to add
(`aref-deploy-sales`, `aref-deploy-secrets`, `aref-deploy-warehouse` and `aref-deploy-malware-scan`, each with its
attachment), 1 to change (the workload boundary), 0 to destroy**. It is less when some of them are there already.
Applying it for one feature gives the rights of the others too. They do nothing while those features are off.
Stop if it shows anything else.

The deploy role has these rights as soon as this is applied, also while the pipeline is off. And even with the pipeline
off, the next deploy builds a new pipeline image, because the code is in it. The forecasting,
document and demand functions share that image.

Then set `sales_pipeline_enabled = true` for `dev` in `infra/envs/dev/variables.tf` and release as usual.

## 2. The first run on dev: what is still to be checked

These were not possible offline. Tick each one before anyone says "it runs on AWS".

| # | Check | How |
|---|---|---|
| 1 | The image loads the code | `aws lambda invoke --function-name aref-dev-sales --payload '{"check":"imports"}' --cli-binary-format raw-in-base64-out /dev/stdout` answers `"ok": true, "tables": 14` |
| 2 | Terraform could make the Glue tables and the workgroup | the deploy's apply step is green, and a second plan shows no change |
| 3 | The run ends in `Done` | section 3, then the state machine's page |
| 4 | Raw cannot be replaced | Two checks. The code: the first run lands 14 files, the second lands 0 and ends in `Done`. The right itself: the two commands below the table. The first must say `implicitDeny`, the second `allowed` |
| 5 | The balance is the laptop's | `ops/run_balance/`: 210,049 raw rows, 0 quarantine, 0 repeats, money 109809274.2030 twice |
| 6 | Athena reads every type | section 4: 121,253 rows, 109809274.2030; one `SELECT * ... LIMIT 5` for each of the 31 tables |
| 7 | The scan limit works | the workgroup shows 100 MB, and a query's "data scanned" is about 1 MB |
| 8 | An unbalanced or stopped run rings the alarm | send a file of nonsense as `incoming/adventureworks/test/FactInternetSales.csv` and start a run: the door refuses it, the run ends in `NeedsAPerson` and the alarm mail comes. Start another run: it ends in `Done`. Delete the file |
| 9 | Time and cost | the seven steps' durations; the first day's cost by tag |
| 10 | Lake Formation is not in the way | if a query says "Insufficient Lake Formation permission", the account's defaults were changed; the tables then need `IAMAllowedPrincipals` |

The right behind check 4. IAM answers what the function's role may do; nothing is written:

```bash
may() { aws iam simulate-principal-policy --policy-source-arn arn:aws:iam::<account>:role/aref-<env>-sales \
  --action-names s3:PutObject --resource-arns "arn:aws:s3:::aref-<env>-sales-<account>/raw/x" "$@" \
  --query 'EvaluationResults[0].EvalDecision' --output text; }
may                                                                                    # a plain write
may --context-entries 'ContextKeyName=s3:if-none-match,ContextKeyValues=*,ContextKeyType=string'     # "only if new"
```

## 3. Send files and run

```bash
B=aref-<env>-sales-<account>
python samples/load_adventureworks.py                     # fills samples/.cache/adventureworks
for t in DimDate DimSalesTerritory DimGeography DimProductCategory DimProductSubcategory DimProduct DimCustomer \
         DimReseller DimPromotion DimCurrency DimSalesReason FactInternetSales FactResellerSales FactInternetSalesReason
do aws s3 cp samples/.cache/adventureworks/$t.csv s3://$B/incoming/adventureworks/$t.csv; done
aws stepfunctions start-execution --state-machine-arn <arn>      # or wait for 01:00 UTC
```

A new sender: add it to `sources` in `specs/sales_tables.yaml` and release. The sample's sender may send only the pinned files.

**The sender is only a folder name.** Anyone who may write to `incoming/` can use any approved name. Before a second sender
gets access, make one role for each, which may write only below `incoming/<its name>/`.

## 4. Read the result

```bash
aws s3 cp s3://$B/gold/live.json -                               # which version is live
aws s3 ls s3://$B/ops/run_balance/                               # one record for each run
aws athena start-query-execution --work-group aref-<env>-sales \
  --query-string 'SELECT count(*), sum(sales_amount) FROM aref_<env>_sales_gold.fact_sales'
```

Bad rows and the reason: table `sales_quarantine` in `aref_<env>_sales_silver`. It shows the live version.
For a run that stopped, use its version from the record:

```bash
python -m sales_pipeline quarantine --store s3://$B --version <version>
python -m sales_pipeline trace --store s3://$B --order SO43697 --line 1     # a number back to its raw line
```

## 5. The alarm rang

The record's `status` and `message` say why. Only with `published` did the live version change.

| Status | Meaning | What to do |
|---|---|---|
| `published`, with a message | The good rows are live. New rows wait, or a file was refused | Read the quarantine, or `ops/refused_files/`. Then the table below |
| `unchanged` or `waiting`, with a message | A file was refused, and there was nothing else to load | The sender sends the file again, as UTF-8 text. If "a person withdrew this file": was that right? If not, `decide <file id> undecided` |
| `stopped` | More than 5% of one file's rows are bad | Read the quarantine. Wrong file: withdraw it. True but unusual values: accept it. Then run again |
| `unbalanced` | Rows or money do not add up | It is a fault in the code or a lost file. Do not force it. Fix, release, run again: it rebuilds from raw |
| `refused` | Totals moved more than 25%, or live sales would disappear | Look at the new files. A product missing in a new product file does this. If it is true, accept the **version** and run again. The yes still counts when the next day's file is in by then, but not for other sales that would disappear, and not after another version has gone live |
| `held` | This release was rolled back | Fix and release. If the release was right: `decide <rules-...> undecided`, with the name from the message |
| `superseded` | Other runs kept publishing first | Run again |
| `failed` | A step broke after its retries | The message and the function's log. Run again when fixed |

No record at all, and the run ended in `Waiting`: one of the 14 files never arrived. Nothing rings for this.
The alarm rings **once** for new waiting rows and for a refused file. What still waits is always in the quarantine table.
It rings on **every run** while the load is blocked: `stopped`, `unbalanced`, `refused` or `held`.

The decisions. `<file id>` is `<Table>-<sha256>`, the name of its record in `ops/raw_files/`:

```bash
decide() { aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload "{\"step\":\"decide\",\"target\":\"$1\",\"decision\":\"$2\",\"reason\":\"$3\"}" /dev/stdout; }
decide <file id or version> accepted  "why it is true"
decide <file id>            withdrawn "why it must not count"
decide <file id or version> undecided "why the decision was wrong"
```

What to do with a row that waits:

| Its case | What to do |
|---|---|
| It never loaded: a bad value, an unknown code | The sender sends the right row in a new file. No decision is needed. The bad row stays in the quarantine and counts nowhere |
| It corrects a row that is live (`id_conflict`) | The live row stays until a person says yes. Is every row of the new file right? Does `detail` say `odd_price`? Then ask the sender first. If all is right, accept the **file** and run again. Its rows take the place of the old ones. To accept only some, ask for a file with only those |
| The value is unusual but true (`odd_price`, `odd_market_day`) | Accept the file |
| The whole file has one more column at the end (`bad_shape`) | Accept the file: the extra column is ignored. Only one is allowed; with more, the contract must change. A column in the middle or at the start: never accept, the values would shift. Ask for the old layout, or change the contract and release |

An accepted file is no longer judged for unusual values. So read all its waiting rows first.

## 6. A wrong number went live

**One wrong file.** Find it with `trace`, or `raw_file` in the gold row. Withdraw it and start a run. The only file of
a table cannot be withdrawn: the sender sends the right one first.

Did the wrong file hold internet sales? Then their sales reasons belong to nothing any more, and the run can end as
`stopped` or `refused`. If the reasons came in a file of their own, withdraw that file too. If their file also holds the
reasons of other sales, the sender first sends a new reasons file without the wrong ones, then withdraw the old one.

**Right now, or the cause is not clear.** Put the last good version back (`published` in `gold/live.json` lists them):

```bash
aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload '{"step":"roll_back","version":"<version>"}' /dev/stdout
```

This also withdraws **every** file the bad version had and the good one had not, right ones too. Each has a record in
`ops/decisions/` with the reason "roll back from ... to ...". Take the right ones back in with `undecided`, then run.

If the code or the contract changed between the two versions, this release is held: each run fails with `held` until
the next release. New files still land in raw, so nothing is lost. Without the record of a version's files
(`ops/versions/`) the roll back is refused and nothing changes.

## 7. Switch off

`sales_pipeline_enabled = false` and release. On dev the bucket goes with everything in it (`force_destroy`). On prod
Terraform refuses to delete a bucket with files. The deploy's plan guard stops a plan that deletes: see
`prod_and_deploys.md` for how an owner lets one through.

## The warehouse: the site reads Aurora DSQL (ADR-0050)

On dev since 28 Dec 2026, on prod since 29 Dec 2026, both at `read`. The same steps for prod, one stage at a time. There the switches are the GitHub variables
`PROD_SALES_PIPELINE` and `PROD_SALES_WAREHOUSE`, and "deploy" means a promote of the same release:
[prod_and_deploys.md](prod_and_deploys.md), part H, has the order.

1. The owner applies the bootstrap lines (`infra/bootstrap`: `deploy_warehouse`, and `AppWarehouse` in the boundary).
2. Set `sales_warehouse = "load"` and deploy. Run the state machine once. **Check:** the step `Load` is green, and
   `data/sales_names.sqlite` is in the artifacts bucket.
3. **Check the answers before anybody reads it.** Copy `data/sales_names.sqlite` from the artifacts bucket. Then run
   `python -m eval.warehouse_parity_eval --names sales_names.sqlite` with `SALES_WAREHOUSE_URL=dsql://admin@<endpoint>` (your own
   AWS user has no right to be `aref_reader`). It only reads. No line may say `DIFFERENT`.
4. Set `sales_warehouse = "read"` and deploy. Ask every example question on the page.
5. Run the forecast pipeline once: only then do forecasts come from the warehouse.

**A new reader** (a function that a deploy adds) is let in by the deploy itself, with the step `grant`, and again by each `load`.

| If this happens | Do this |
|---|---|
| Answers are wrong or slow | Set `sales_warehouse = "load"` and deploy: the site reads its own file again |
| You want `off` after `read` | Go to `load` first and run the forecast pipeline once. Before that, the forecast store in S3 still points to the cluster |
| "the names file could not be read" when the app starts | The step `Load` never finished: run the state machine |
| `relation ... does not exist` | The app is more than three versions behind: publish any code change, so it restarts |
| `LoadMismatch` | Nothing was switched. Run the state machine again; it starts that version from the beginning |
