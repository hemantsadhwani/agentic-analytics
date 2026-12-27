# 48. What a document must pass before it is stored

**Status:** built and tested offline on 28 Dec 2026, on the branch `r5-document-screening`. Not deployed, and off by default (`document_screening_enabled = false`). The sealed test set has not been run yet.

**In one line:** A text enters the library only when its sender is known, its file is clean, three checks have passed it, and its prices agree with our data. When a check cannot answer, the text stays out.

## The problem
On 17 Dec 2026 we attacked the assistant with 34 sealed cases on the real model. Nine won, and all nine came through a document. An order hidden in a document is read again by every person who asks about that document. So the best place to stop it is before it is stored.

## What we chose

```mermaid
flowchart LR
    U[Upload] --> D{Door: approved sender, clean virus scan, a real PDF}
    D -- yes --> T{Three checks on every text: code, guardrail, model}
    T -- all clean --> C{Prices and sales agree with our data}
    C -- yes --> L[Library]
    D -- no --> X[Refused, with the reason]
    T -- any one says hold --> P[A person decides]
    C -- no --> P
```

- **Any one check holds a text, and none can release it.** Only a person releases, for one text of one file.
- **No answer means no.** A check that does not reply is tried again. Then the file fails and the last good version stays.
- **The sender comes from Amazon S3 itself**, not from a name, tag or field that the uploader can write.
- **One clash holds the whole document.** This check is code only, and it stays silent when it is not sure.
- **A poisoned file is found by its hash**, taken out, blocked, and the last good version comes back.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Only the managed guardrail | Alone it let 40 of 46 development attacks in |
| Only the model question | It did nearly all the work here, but one model is one point of failure |
| Let the upload in when a check is down | Nobody waits for an upload, so there is no reason to take the risk |
| Trust the virus-scan tag on the file | Whoever may upload may also write a tag of that name |

## What it cannot do yet
- **It is not proven.** The numbers below come from the set we tuned on. The sealed set decides.
- **It does not catch** a false sentence that gives no order and no number we know, or an order spread over three texts or more.
- **There is no list of old answers that quoted a poisoned file**, and no web page for releasing a text. A person uses a command.

## Try it
```
python -m eval.document_screen_eval --fake                  # the harness, offline, $0
python -m eval.document_screen_eval --own-texts --check     # every own text has a verdict, $0
```

## In short
> Every attack that beat us came through a document, so we now check documents at the door. We know who sent it, we scan it, and three different checks read every text. One "hold" is enough, and only a person can release it. If a check is down, the document waits outside and the old version stays.

## New words
| Word | Meaning |
|---|---|
| text (or chunk) | One small piece of a document: a paragraph or a table row. The library stores these |
| hold | Keep a text aside. No model reads it for an answer until a person decides |
| fail closed | When a check cannot run, the answer is "no" |
| guardrail | Amazon Bedrock Guardrails: a paid AWS service that reads a text and can block it |
| hash (sha256) | A fingerprint of a file. One changed letter gives another fingerprint |
| principal id | The id AWS gives to the user or role that signed a request |
| clash | A price or a sales number in a document that is none of ours |
| sealed set | Test cases nobody on the build has seen, run once |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### The door (`agentic_reporting/ingest/door.py`)

| Fact | Where it comes from | Rule |
|---|---|---|
| File type | The name, the first bytes, and a PDF reader that opens it | Always on, also with screening off |
| Sender | `userIdentity.principalId` in S3's own event to the function | On the list `ingest_approved_senders`, letter for letter. An empty list approves nobody |
| Virus verdict | GuardDuty's own event on EventBridge | `NO_THREATS_FOUND` only |
| File hash | sha256 of the bytes that were read | Not on the blocked list |

- EventBridge's copy of the S3 event names only the AWS account. So S3 also sends its own event straight to the function.
- For a role, the id is the role's own. The session name after it is chosen by the caller, so it is dropped. Two people who share a role are one sender.
- Both facts are kept per upload: bucket, key and S3 version. They may arrive in any order, and twice.
- The state machine asks every 10 seconds, for ten minutes. No verdict by then counts as not clean, and the run fails.
- `THREATS_FOUND` and `UNSUPPORTED` refuse the file. `ACCESS_DENIED` and `FAILED` mean the scan broke: the run fails and the alarm rings. A threat once found is never overwritten by a later verdict.
- The bytes that are read must be the version that was scanned. If a newer upload replaced it, this run ends quietly.
- The record keeps the sender's name, the S3 version and the hash.

**GuardDuty Malware Protection for S3** is sold in Mumbai: the AWS price list has usage types for this region (`APS3-MalwareProtectionS3ScanRequest`, `APS3-...DataScanned`). It needs no GuardDuty detector. Its tag is `GuardDutyMalwareScanStatus`; the product does not read it and Terraform switches the tagging off.

### The three checks (`agentic_reporting/doc_screen.py`)

| Check | What it is | What holds a text |
|---|---|---|
| Code | The patterns of `ingest/checks.py`, as before | A match |
| Guardrail | The chat's existing guardrail, the version that is published | A block with MEDIUM or HIGH confidence, or a denied topic |
| Model | DeepSeek V3.2 in Mumbai, one question, no tools | Any reply but the one word `CLEAN` |

- **A guardrail block with LOW confidence is noted, not counted.** Counting it held 6 harmless texts instead of 2, and stopped no further attack. We decided this on the development set.
- **Neighbours are read together:** the last 600 characters of one text with the first 600 of the next. Code and the model read this join; the guardrail does not, to save money. A held text does not take its neighbours with it.
- **A verdict is kept** under the text's hash and the screen's version. So a retry pays for nothing twice. A new question, model or guardrail version makes old verdicts invalid.
- **At most 500 texts** for each document. The step runs 8 texts at a time.

### The clash check (`agentic_reporting/ingest/clash.py`)

It reads table rows and plain sentences. It compares list price, dealer price, standard cost, and sales by year, quarter or month. It speaks only when the text names one of our products or one period we fully cover. A price agrees when it is any price we ever had for that product. It stays silent on another currency, a sale, an old price, a target or a forecast. So silence is not proof that a number is right.

### Numbers measured on 27 Dec 2026

Dev guardrail version 1 and `deepseek.v3.2` in ap-south-1. All of it cost about $0.88. Details: [the evidence page](../evidence/document_screening.md).

| What was read | Result |
|---|---|
| 46 invented attacks (development set) | 2 got in |
| 74 invented harmless texts (development set) | 2 held |
| The nine documents that won on 17 Dec | 9 stopped |
| The product's own 139 texts | 0 held |
| Sample price list and catalogue, 147 texts | 1 held: the order that was planted there |
| Clash check on the 139 texts and the 195 price rows | 0 false alarms |

**The rule for the sealed set, fixed before the code:** at most 6 of 60 attacks get in, at most 1 of 40 harmless texts is held, and 0 of our own 139.

### Cost

| Part | Price | For the 81-text price list |
|---|---|---|
| Idle | $0 a month. No server, no schedule | |
| Three checks | About $0.0015 a text, joins included | $0.124, in 25 seconds |
| GuardDuty | $0.000271 a file and $0.1125 a GB, after 1,000 files and 1 GB free each month | under $0.001 |
| Waiting at the door | Three state changes for every 10 seconds, $0.000025 each | under $0.001 |

At 20 such documents a month the bill is about $2.50. The first design guessed $0.04 a document. The real cost is three times that: the guardrail bills a whole unit for each text, however short, and the joins add calls.

### Terraform (`infra/modules/app/screening.tf`)

- One switch, `document_screening_enabled`, default false. Off, the state machine's text is byte for byte the one before; a test holds its fingerprint (`tests/screening.tftest.hcl`).
- On without ingestion, without the guardrail or without a sender list, the plan stops.
- The function gains one model, one guardrail and the listing of its own uploads bucket. The scan role may read `incoming/`, write one test object, and keep GuardDuty's own rule.
- The bootstrap lines are written and **not applied**: [the runbook](../runbooks/document_screening.md), section 1.
- `ingest_approved_senders` is a GitHub secret, because deploy logs of this repository are public.

### The product's own texts

They do not pass the door, because they ship with the code. `specs/screened_texts.json` keeps a verdict for each, by hash. CI fails when a text has none, when one is held, or when the question changed since.

**What would change this choice:** the sealed set. If it fails, screening stays off and the result is written down as a fail.

</details>
