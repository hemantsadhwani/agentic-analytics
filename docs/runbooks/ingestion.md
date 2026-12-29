# Runbook: document ingestion (ADR-0038)

How uploaded PDFs reach the chat, how to switch ingestion on, how to upload, remove and inspect a
document, what to do when a run fails, and what it costs. Profile `agentic`, ap-south-1. `<env>`
is `dev` or `prod`; every name starts with `aref-<env>`.

**Screening** (approved senders, a virus scan, a model question on every text, a look for hidden words) is built and off by default:
[its own runbook](document_screening.md), [ADR-0048](../adr/0048-screen-documents-before-they-are-stored.md).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before it can be switched on (once, by the owner)

`ingest_enabled` defaults to `false`, so merging the code changes no deploy. Switching it on
creates a Step Functions state machine and two EventBridge rules. Today the deploy role may
create neither, and the workload boundary does not let a role start a state machine. The owner
applies these lines to `infra/bootstrap/` (never a workflow) and runs the bootstrap apply:

- **Deploy policy** (`deploy_policy.json.tftpl`): create, change and delete state machines and
  event rules named `aref-dev-*` / `aref-prod-*` only; pass `aref-*` roles to
  `states.amazonaws.com` and `events.amazonaws.com` as well.
- **The document index** (added 23 Dec 2026; apply it BEFORE merging the S3 Vectors change, or the deploy
  stops at "Fill the document index"): a new managed policy for the deploy role (`document_index_policy.json.tftpl`:
  make and fill indexes in the buckets `aref-dev-*` and `aref-prod-*`, no delete of an index or bucket), and one
  statement in the boundary (`AppDocumentIndexes`: search and write rows in the same buckets).
- **Boundary** (`boundary.json.tftpl`): `states:StartExecution` on `aref-*` state machines
  (the rule's role); `bedrock:InvokeModel` on foundation models in the other five Asia Pacific
  regions, only through an `apac.` inference profile from this account (Nova Lite is called
  that way).

The exact JSON, line by line with what each line does and does not allow, is in the owner's
review page. Textract, Data Automation and the Tokyo reranker need lines only if they are ever
chosen; the measured choice uses none of them. So `ingest.tf` accepts only `ingest_parser = "own"`
and grants the function no Textract or Data Automation action (a Terraform test holds both).

Then set `ingest_enabled = true` in `infra/envs/<env>` and release as usual (push to `main` for
dev; "Promote to prod" for prod). After the deploy, call the function once:

```bash
aws lambda invoke --function-name aref-<env>-ingest --payload '{"check":"imports"}' \
  --cli-binary-format raw-in-base64-out /dev/stdout
```

It must answer `"ok": true` with the module list.

## 2. What exists when it is on

| Resource | Name | What it is for |
|---|---|---|
| S3 bucket | `aref-<env>-docs-<account>` | Uploads. Private, versioned, HTTPS only. Files go in `incoming/<folder>/<name>.pdf`. |
| EventBridge rules | `aref-<env>-ingest-created`, `-deleted` | An upload starts a run; a person's delete (a delete marker) removes the document. The lifecycle expiry of old versions does NOT remove anything. |
| State machine | `aref-<env>-ingest` (Standard) | One step per layer. Execution history is kept 90 days by Step Functions itself. |
| Lambda (image) | `aref-<env>-ingest` | Every step. The pipeline image with its own command. |
| S3 prefix | `s3://aref-<env>-artifacts-<account>/docs/` | Everything the layers write (below). |
| Alarm | `aref-<env>-ingest-failed` | Any failed execution in five minutes. |

What is under `docs/`:

| Key | What it is |
|---|---|
| `records/<doc>.json` | One record per document: hash, status, counts, cost, the last error |
| `work/<doc>/<sha12>/` | That version's steps: `source.pdf`, `parsed.json`, `described.json`, `chunks.jsonl`, and the checked result (`kept.jsonl`, `quarantine.jsonl`, `graph.jsonl`) until `index` publishes it |
| `images/`, `captions/`, `reads/` | Pictures and what the vision models said, by picture hash (paid once) |
| `chunks/<doc>.jsonl` | The chunks that passed the checks (what is indexed) |
| `quarantine/<doc>.jsonl` | The chunks that failed, each with its reason |
| `graph/<doc>.jsonl` | Chunk to product links, for the knowledge graph; nothing loads them yet |
| `index/docs_index.sqlite` | The index file of releases before 23 Dec 2026. Nothing writes it now; it is kept so such a release can be rolled back to |

The index itself is in Amazon S3 Vectors, bucket `aref-<env>-vectors-<account>` ([ADR-0041](../adr/0041-document-index-on-s3-vectors.md)).
Each document is its own part, `doc:<id>`; the product's own texts are the part `catalogue`, written by every deploy.

## 3. Who may read a document

The folder decides, from `specs/documents.yaml` (source `doc`, `folders`): `public` = everyone
who may use the chat, `finance` = the `finance` group. A folder not listed is refused at the door.
The groups are read from the person's sign-in token on every question. A group gives documents only,
never a role. Terraform makes the `finance` group; add a person, who then signs in again:

```bash
aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username asha --group-name finance
```

A new folder needs three things: its line in `specs/documents.yaml`, a group with the same name in
`infra/modules/app/auth.tf`, and a deploy.

To change who may read a file, move it: the old key's delete removes it, the new key's upload
indexes it with the new readers.

## 4. Upload, replace, remove

```bash
aws s3 cp price_list.pdf s3://aref-<env>-docs-<account>/incoming/public/price_list.pdf
aws s3 rm s3://aref-<env>-docs-<account>/incoming/public/price_list.pdf      # takes it out
```

The document id is the file name in lower case with dashes (`price-list`). Uploading the same
bytes again does nothing (`unchanged`); a changed file replaces the old version only when its run
finishes. While the last step writes (about a second), a question can see old and new chunks together. The chat finds the new text from the next
question on.

## 5. Inspect

```bash
aws s3 cp s3://aref-<env>-artifacts-<account>/docs/records/price-list.json - | python -m json.tool
aws s3 cp s3://aref-<env>-artifacts-<account>/docs/quarantine/price-list.jsonl -
aws stepfunctions list-executions --state-machine-arn <arn> --status-filter FAILED --max-results 5
curl -s https://<site>/api/health | python -m json.tool      # "document_index": the index in use
python infra/document_index.py show --env <env>              # how many chunks each part holds
```

On a laptop, against a folder instead of S3 (offline, $0 with the fake vision):

```bash
python -m agentic_reporting.data.ingest samples/documents/*.pdf --vision fake --store .agentic_reporting/ingest
python -m agentic_reporting.data.ingest --status --store .agentic_reporting/ingest
```

## 6. When a run fails

| Record status / error | Meaning | What to do |
|---|---|---|
| `rejected` (`Rejected`) | The file broke a rule: not a PDF, too big (20 MB), too many pages (60), pictures (80) or scanned pages (10), wrong folder | Nothing is indexed. Fix the file; upload again. A refusal is not an outage: the execution succeeds. |
| `not published` (`NothingToPublish`) | No text of the new version may be shown: all are held, or it has none. The live version stays, unless it is this very file | The alarm rings, so a person looks. See `quarantined` in the record. With screening on: [release or take out](document_screening.md). Else upload a corrected file |
| `failed` (`ParseFailed`) | The parser gave up on the file | Open the record's `error.cause`. Try the file on a laptop with the CLI. |
| `failed` (`Throttled`, `IndexBusy`) after retries | Bedrock said slow down six times; or other runs replaced the index four times in a row | Upload again later; every step continues where it stopped. |
| `failed` (`IndexRejected`) | The new index failed its gate (a quarantined chunk in it, a chunk missing, a duplicate id) | The old index stays. This is a bug: open an issue with the record. |
| A chunk in `quarantine/` with `unconfirmed_numbers` | A number read from pixels that the second source did not confirm | Expected for a bad scan. A person checks it; a cleaner scan fixes it. |

The previous version of a document stays in the index until a new version finishes.

## 7. Switch off

Set `ingest_enabled = false` and release. The uploads bucket and the `docs/` prefix are deleted
with it only when `force_destroy` is on; the chat then keeps the rows it last copied until its
next cold start, and after that answers from its own sources only.

## 8. Cost

Idle: nothing runs and nothing is billed but S3 storage (a few MB). Per document, measured on the
samples (`docs/evidence/ingestion.md`): parsing $0 (our own code), captions and scan reads well
under one cent per page with pictures, embeddings a fraction of a cent. One Standard state
machine transition costs $0.000025; a document takes about 15.
