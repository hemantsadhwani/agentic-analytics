# Runbook: the sales data pipeline (ADR-0047)

How to switch it on, send a file, read the result, and what to do when a run stops. **Not deployed yet.**
Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`. The live site does not read these tables.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before switching on: the owner applies

The deploy role may not touch Glue or Athena today. One new managed policy lets it, and only for this product's names:

- `infra/bootstrap/sales_policy.json.tftpl`: make, change and delete the databases `aref_dev_sales_*` and
  `aref_prod_sales_*`, their tables, and the workgroups `aref-dev-*` and `aref-prod-*`. No right to run a query.
- `infra/bootstrap/oidc.tf`: the policy `aref-deploy-sales` and its attachment to `aref-deploy`.

The workload boundary does not change. Apply the bootstrap by hand, never from a workflow. The plan must show
**2 to add, 0 to change, 0 to destroy**.

Then set `sales_pipeline_enabled = true` for `dev` in `infra/envs/dev/variables.tf` and release as usual.

## 2. The first run on dev: what is still to be checked

These were not possible offline. Tick each one before anyone says "it runs on AWS".

| # | Check | How |
|---|---|---|
| 1 | The image loads the code | `aws lambda invoke --function-name aref-dev-sales --payload '{"check":"imports"}' --cli-binary-format raw-in-base64-out /dev/stdout` answers `"ok": true, "tables": 14` |
| 2 | Terraform could make the Glue tables and the workgroup | the deploy's apply step is green, and a second plan shows no change |
| 3 | The run ends in `Done` | section 3, then the state machine's page |
| 4 | Raw cannot be replaced | the first run lands 14 files; the second run lands 0 and ends in `Done` |
| 5 | The balance is the laptop's | `ops/run_balance/`: 210,049 raw rows, 0 quarantine, 0 repeats, money 109809274.2030 twice |
| 6 | Athena reads every type | section 4: 121,253 rows, 109809274.2030; one `SELECT * ... LIMIT 5` for each of the 31 tables |
| 7 | The scan limit works | the workgroup shows 100 MB, and a query's "data scanned" is about 1 MB |
| 8 | An unbalanced or stopped run rings the alarm | send a file of nonsense as `FactInternetSales.csv`: it is refused at the door, no alarm. Then start a run with the function's memory at 128 MB: it fails and the alarm mail comes. Put the memory back |
| 9 | Time and cost | the seven steps' durations; the first day's cost by tag |
| 10 | Lake Formation is not in the way | if a query says "Insufficient Lake Formation permission", the account's defaults were changed; the tables then need `IAMAllowedPrincipals` |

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

## 5. A run did not publish

The live version is untouched. The record's `status` and `message` say why.

| Status | Meaning | What to do |
|---|---|---|
| `stopped` | More than 5% of one file's rows are bad | Read the quarantine. Wrong file: withdraw it. True but unusual values: accept it. Then run again |
| `unbalanced` | Rows or money do not add up | It is a fault in the code or a lost file. Do not force it. Fix, release, run again: it rebuilds from raw |
| `refused` | Totals moved more than 25% | Look at the new files. If it is true, accept the **version** |
| `superseded` | Other runs kept publishing first | Run again |
| `failed` | A step broke after its retries | The message and the function's log. Run again when fixed |

No record at all, and the run ended in `Waiting`: one of the 14 files never arrived. Nothing rings for this.
A file that did not enter raw is in `ops/refused_files/`.

The two decisions. `<file id>` is `<Table>-<sha256>`, the name of its record in `ops/raw_files/`:

```bash
decide() { aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload "{\"step\":\"decide\",\"target\":\"$1\",\"decision\":\"$2\",\"reason\":\"$3\"}" /dev/stdout; }
decide <file id or version> accepted  "why it is true"
decide <file id>            withdrawn "why it must not count"
```

A single corrected row needs no decision: the sender sends it again in a new file. The bad one never took its place.

## 6. A wrong number went live

1. Find the raw file: `trace`, or `raw_file` in the gold row.
2. Withdraw that file, so the next run leaves it out.
3. Put the last good version back (`published` in `gold/live.json` lists them):

```bash
aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload '{"step":"roll_back","version":"<version>"}' /dev/stdout
```

The version taken off is remembered. No run publishes it again. If the fault was in the code, fix it and release: the
next run makes a new version from raw.

## 7. Switch off

`sales_pipeline_enabled = false` and release. On dev the bucket goes with everything in it (`force_destroy`). On prod
Terraform refuses to delete a bucket with files. The deploy's plan guard stops a plan that deletes: see
`prod_and_deploys.md` for how an owner lets one through.
