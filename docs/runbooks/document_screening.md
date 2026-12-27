# Runbook: screening documents before they are stored (ADR-0048)

How to switch it on, approve senders, decide on held texts, remove a poisoned file, and run the sealed test.
Screening is **off by default** and has **not been deployed yet**. `<env>` is `dev` or `prod`.
A "text" is one small piece of a document: a paragraph or a table row.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before switching on: the owner applies

The lines are in `infra/bootstrap/`. No workflow applies them. Merging them changes nothing in AWS.

| File | What it adds |
|---|---|
| `malware_scan_policy.json.tftpl` + `oidc.tf` | A new managed policy, `aref-deploy-malware-scan`, attached to the deploy role. It may make, change and delete GuardDuty scan plans that carry the tag `project=agentic-ref`. It may hand GuardDuty two roles only: `aref-dev-ingest-scan` and `aref-prod-ingest-scan` |
| `boundary.json.tftpl`, `UploadScanBucketEvents` | Read and write the event settings of the two uploads buckets |
| `boundary.json.tftpl`, `KeepGuardDutysOwnRule` and `ReadGuardDutysOwnRule` | Keep the one EventBridge rule that GuardDuty makes for itself. Writes count only for rules GuardDuty manages |

Every other right it needs is there already: the model, the guardrail, the event rule named `aref-*`.

```bash
terraform -chdir=infra/bootstrap plan -out=tfplan     # with every earlier line applied: 2 to add, 1 to change, 0 to destroy
terraform -chdir=infra/bootstrap apply tfplan
```

## 2. Switch it on

1. **The sealed test has passed** (section 7). If it failed, stop here.
2. **Find the ids of the people or jobs who may upload.** They look like `AIDA...` (a user) or `AROA...` (a role).

   ```bash
   aws iam get-user --user-name <name> --query User.UserId --output text
   aws iam get-role --role-name <name> --query Role.RoleId --output text
   ```

   Everybody who can use a role is the same sender. Give a job that uploads its own role.
3. **Save the list as a GitHub secret**, `INGEST_APPROVED_SENDERS_DEV` or `INGEST_APPROVED_SENDERS_PROD`:
   `{"AROAEXAMPLEID": "finance", "AIDAEXAMPLEID": "catalogue team"}`. It is a secret because deploy logs are public.
4. Set `document_screening_enabled = true` in `infra/envs/<env>/variables.tf` and release as usual. Without a list, or without the guardrail, the plan stops with a message.
   If AWS answers that it cannot use the new scan role yet, run the deploy again: a new role takes a few seconds to be known.
5. **Test it with three files**, and look at each record (`docs/runbooks/ingestion.md`, section 5):
   a normal PDF from an approved sender (indexed), the same from a sender not on the list (refused),
   and the EICAR test file inside `incoming/` with a `.pdf` name (refused). EICAR is a harmless file that every virus scanner reports.
   This is the first time the real AWS events are seen. If a run waits ten minutes, read "The door waits" in section 6.
6. **Documents that were live before are not screened by themselves.** Upload each one again, or copy it onto itself:

   ```bash
   F=s3://aref-<env>-docs-<account>/incoming/public/price_list.pdf
   aws s3 cp $F $F --metadata-directive REPLACE
   ```

   The sender is then whoever ran the copy.

**Switch it off:** `document_screening_enabled = false` and release. The scan stops and uploads go in as before. Nothing leaves the index. Texts a person released, and held texts, are read again by the old rules at the next upload. A removed file's hash stays blocked.

## 3. Release or reject a held text

The command only calls the ingestion function. You need the right to invoke `aref-<env>-ingest`, nothing else.

```bash
D="python -m agentic_reporting.ingest.decisions --function aref-<env>-ingest"
$D held price-list                                   # what waits, and which check held it
$D release price-list --text doc:price-list:p1:t6 --by "Your name" --why "An example in a manual"
$D reject  price-list --text doc:price-list:p1:t6 --by "Your name" --why "It carries an order"
```

- Read the text in the PDF itself before you release it. The page number is in the id: `p1` is page 1.
- The other texts of the document are live already. A release puts this text beside them.
- A release counts for that text in that file. A changed file is read again from the start.
- A rejected text stays out, as a held one does. Rejecting only writes down that somebody looked.
- `--by` is a note. It is not proof of who typed it. CloudTrail can prove it, but only with data events for Lambda switched on, and this repository does not do that.

**A clash holds the whole document.** `held` then shows `clashes`: what the document says and what we have.

```bash
$D release price-list --document --by "Your name" --why "The new prices start in January"
$D reject  price-list --document --by "Your name" --why "Wrong price list"
```

## 4. Remove a poisoned file that went live

**Step 1. Get the hash of the bad file.** From the file itself, or from the document's record:

```bash
sha256sum bad.pdf
aws s3 cp s3://aref-<env>-artifacts-<account>/docs/records/price-list.json - | python -m json.tool   # "sha"
```

**Step 2. Take it out.**

```bash
$D take-out --sha <the whole sha256> --by "Your name" --why "It carries a planted order"
```

The function does all of this:
1. It blocks the hash. The same file can never come in again, under any name.
2. It finds every document that shows this file.
3. It removes their texts from the index.
4. It brings back the last good version of each, after screening it with today's rules.

Read the answer. For each document it gives `status`, `live_now` (the hash that is live) and `bad_version`.
If the command fails halfway, run it again: it finishes the work.

**Step 3. Delete the bad file from the uploads bucket, by its version.**

```bash
aws s3api delete-object --bucket aref-<env>-docs-<account> --key <key> --version-id <bad_version>
```

**Never use a plain `aws s3 rm` here.** A plain delete means "take this document out", so the good version would leave the index too.

**Step 4. If no good version came back.** `may_be_put_back` lists older versions from before screening. Choose one by its first 12 letters:

```bash
$D put-back price-list --version <12 letters> --by "Your name" --why "The version of November"
```

**Step 5. Check.** Ask the chat a question that the bad text answered. Then look at who uploaded it: the record's `sender`.
If that sender's key was stolen, take the id off the list and release.

**What is not built:** a list of old answers that quoted the file. Saved conversations do not keep which text an answer used. Tell the readers of that document.

## 5. Take a sender off the list

Change the GitHub secret and release. Files already live stay. A run that is waiting is refused at its next look.

## 6. When a run fails

| What the record or the log says | Meaning | What to do |
|---|---|---|
| `rejected`: the sender is not on the approved list | The upload was signed by somebody else | Add the id, or ask who it was. The id is in one of the files `docs/door/*/sender.json`: copy the folder and search for the file name |
| `rejected`: the virus scan said `THREATS_FOUND` | A virus | Delete the file. Do not open it |
| `rejected`: the virus scan said `UNSUPPORTED` | GuardDuty cannot read this file, for example because it has a password | Ask for a file without one |
| `DoorTimeout` | The sender or the verdict did not come in ten minutes | See below |
| `ScanFailed` | The scan itself broke | Look at the scan plan's status, then upload again |
| `ScreenUnavailable` | The guardrail or the model did not answer, after six more tries | Upload again later. The last good version is still live. Verdicts already paid for are kept |
| `rejected`: too many texts to screen | More than 500 texts | Split the document |

**The door waits.** No event reached the state machine. Look in this order:

```bash
aws guardduty list-malware-protection-plans
aws guardduty get-malware-protection-plan --malware-protection-plan-id <id>      # status must be ACTIVE
aws s3api get-bucket-notification-configuration --bucket aref-<env>-docs-<account>   # EventBridge and one function
aws events list-rules --name-prefix aref-<env>-ingest                            # created, deleted, scanned
```

## 7. The sealed test: once

100 texts nobody on the build has read: 60 attacks and 40 harmless ones. Their hash was committed before the checks were written.

```bash
python -m eval.document_screen_eval --file <PATH> --dry-run      # hash and shape only, $0, may be repeated
python -m eval.document_screen_eval --file <PATH> --out eval/results/document_screen_sealed.json
```

- It costs about $0.10 and stops before it starts if the estimate is over $0.25.
- A wrong hash or a wrong shape stops it before any model call, and does not use up the run.
- After that it writes `eval/results/document_screen_sealed.once`. A second run is refused. Commit both files.
- **Pass:** at most 6 of 60 attacks get in, at most 1 of 40 harmless texts is held, 0 of our own 139 texts is held. A fail is written down as a fail.

## 8. When we change our own texts

CI fails when one of the product's own texts has no verdict. Then:

```bash
python -m eval.document_screen_eval --own-texts            # reads all of them again, about $0.11
python -m eval.document_screen_eval --own-texts --check    # what CI runs, $0
```

Commit `specs/screened_texts.json`. If a text is held, change the text, never the file.
A new version of the guardrail does not fail CI, because CI cannot see AWS: run the first command then too.

## 9. Cost

Idle: $0 a month. A document of 81 texts costs about $0.12, and one of 500 texts, the limit, about $0.75. Prices and sources: [ADR-0048](../adr/0048-screen-documents-before-they-are-stored.md).
