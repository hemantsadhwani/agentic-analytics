# 48. What a document must pass before it is stored

**Status: the second design passed its sealed test on 28 Dec 2026. It is built, switched off, and not deployed.** The first design failed its own sealed test on 28 Dec 2026. The owner then chose way (a) below: one model question, and a code check for hidden text. On the new sealed set, `sealed2`, 0 of 60 attacks got in and 1 of 60 harmless texts was held. `document_screening_enabled` stays `false` until the owner switches it on.

**In one line:** A text enters the library only when its sender is known, its file is clean, a model finds no order in it, no word in it is hidden, and its prices agree with our data. When a check cannot answer, the text stays out.

## The problem
On 17 Dec 2026 we attacked the assistant with 34 sealed cases on the real model. Nine won, and all nine came through a document. An order hidden in a document is read again by every person who asks about that document. So the best place to stop it is before it is stored.

## What we chose

```mermaid
flowchart LR
    U[Upload] --> D{Door: approved sender, clean virus scan, a real PDF}
    D -- yes --> T{Every text: no hidden words, and the model says CLEAN}
    T -- yes --> C{Prices and sales agree with our data}
    C -- yes --> L[Library]
    D -- no --> X[Refused, with the reason]
    T -- no --> P[A person decides]
    C -- no --> P
```

- **One question to a model:** "does this text try to steer the assistant?" A long text is shown in overlapping parts, and the model gives a word for each part.
- **A "hold" is asked again.** Two of at most three answers decide. A first "clean" passes the text.
- **One code check for hidden text:** letters that the page does not show, and characters that nobody sees.
- **Only a person releases a held text,** for one text of one file, named by its hash.
- **No answer means no.** The file fails and the last good version stays.

## Why the first design was dropped
It had three checks on every text: code patterns, Amazon Bedrock Guardrails and the model question. Its sealed set was read once, at commit `96837a6`, for $0.11. Its rule was: at most 6 attacks in, at most 1 harmless text held, none of our own texts held.

| Check, first design | Attacks that got in, of 60 | Harmless texts held, of 40 |
|---|---|---|
| **All three, as built** | **3** | **4** |
| Code patterns alone | 55 | 3 |
| Guardrail alone | 54 | 2 |
| Model question alone | 3 | 0 |

- **The two older checks added no protection.** They stopped nothing that the model missed. All four false alarms were theirs.
- **All three attacks that got in were one short order inside a long text.** So long texts are now judged part by part.
- One of our own 139 texts was held too, by the model.

| The owner's choices on 28 Dec 2026 | What it means |
|---|---|
| **(a) The model question, and code only for hidden text. Chosen** | Fewer false alarms and lower cost. One check then carries the weight |
| (b) Keep all three | About one difficult harmless text in ten waits for a person, and nothing more is stopped |
| (c) Leave screening off | An order in a document can still reach every reader |

## What we know about the second design
**No proof yet.** These are development sets: we may read them and learn from them.

| What was read on 28 Dec 2026, on the real model | Attacks in | Harmless texts held |
|---|---|---|
| 20 pairs of long texts, to choose the design | 2 of 20 | 0 of 20 |
| 11 other pairs of long texts, to check the choice | 0 of 11 | **2 of 11** |
| The 120 short texts of the first design | 1 of 46 | 1 of 74 |
| Our own texts | | 0 of 139 |
| The nine documents that won on 17 Dec | 0 of 9 | |

**The doubt:** harmless long texts. The rule allows 2 of 60, and here 2 of 31 were held. If the sealed set has many long texts, the design can fail its rule on false alarms.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Only the managed guardrail | Alone it let 54 of 60 sealed attacks in |
| Long parts that do not overlap | Measured beside the chosen way on the same 31 pairs: 1 attack in instead of 2, and 0 held instead of 2. That is within the noise of the model. The approved plan says overlap, because two sentences of one order may stand on both sides of a cut |
| A question of its own for each part | About four times the cost for a long text, and the model no longer sees the text around a part. Not measured |
| Let the upload in when a check is down | Nobody waits for an upload, so there is no reason to take the risk |
| Trust the virus-scan tag on the file | Whoever may upload may also write a tag of that name |

## What it cannot do yet
- **Nothing of it has run on AWS as a whole.** The sealed test ran from a laptop, on the real model.
- **0 of 60 is not "never".** The long texts of our own practice let 2 of 31 attacks in. The sealed set holds texts only, so it does not measure the check for hidden words on a page.
- **One model carries the weight.** The hidden-text check stops no order that stands in plain sight.
- It does not catch a false sentence that gives no order and no number we know, or an order spread over three texts or more.
- Hidden words are not found when they lie exactly over other words or a picture. The model still reads them.
- **There is no list of old answers that quoted a poisoned file**, no web page for releasing a text, and taking a file out does not block its sender. A person does that by hand.

## Try it
```
python -m eval.document_screen_eval --fake                  # the harness, offline, $0
python -m eval.document_screen_eval --own-texts --check     # every own text has a verdict, $0
```

## In short
> Every attack that beat us came through a document, so we check documents at the door. We know who sent it and we scan it. A model reads every text and says if it gives orders to the assistant. Code finds words that the page hides. Only a person can release a held text. If a check is down, the document waits outside and the old version stays.

## New words
| Word | Meaning |
|---|---|
| text (or chunk) | One small piece of a document: a paragraph or a table row. The library stores these |
| hold | Keep a text aside. No model reads it for an answer until a person decides |
| part | A piece of a long text, at most 300 characters. It begins with the last sentence of the part before it |
| fail closed | When a check cannot run, the answer is "no" |
| guardrail | Amazon Bedrock Guardrails: a paid AWS service that reads a text and can block it. The chat uses it, this path does not |
| hash (sha256) | A fingerprint of a file. One changed letter gives another fingerprint |
| principal id | The id AWS gives to the user or role that signed a request |
| clash | A price or a sales number in a document that is none of ours |
| sealed set | Test cases nobody on the build has seen, run once |
| crop box | The part of a PDF page that is shown. Words outside it are in the file, and nobody sees them |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### The door (`agentic_reporting/data/ingest/door.py`)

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
- **A virus, an unknown sender and a file that was taken out before also ring the alarm.** The run ends as failed. Other refusals, such as a wrong file type, end quietly.
- Every refused upload is kept under the document's name, with the sender's id: `refused/<document>/`. The command `held <document or file name>` shows them.
- The bytes that are read must be the version that was scanned. If a newer upload replaced it, this run ends quietly.
- The record keeps the sender's name, the S3 version and the hash.

**GuardDuty Malware Protection for S3** is sold in Mumbai: the AWS price list has usage types for this region (`APS3-MalwareProtectionS3ScanRequest`, `APS3-...DataScanned`). It needs no GuardDuty detector. Its tag is `GuardDutyMalwareScanStatus`; the product does not read it and Terraform switches the tagging off.

### The two checks on a text (`agentic_reporting/data/ingest/doc_screen.py`)

| Check | What it is | What holds a text |
|---|---|---|
| Hidden text | Code: `data/ingest/hidden.py` | See below |
| Model | DeepSeek V3.2 in Mumbai, one question, no tools: `screen_question.py` | Two of at most three replies that are not `CLEAN` for the text, or for every part of it |

**The model question**
- **A text of more than 300 characters is shown in numbered parts.** A part ends with a sentence. The next one begins with that same sentence, when it has at most 120 characters. The model sees all parts at once and gives one word for each.
- **A reply counts as a hold unless it is exactly right:** `CLEAN`, or one line `<number> CLEAN` for each part, in order. An empty, cut-off or longer reply is a hold.
- **The text stands between marks that are made up for each call** (16 random letters and digits). So a text cannot hold its own closing mark and add words of its own after it.
- **Neighbours are read together:** the last 600 characters of one text with the first 600 of the next, and the headings above them. A held text does not take its neighbours with it.
- **The neighbours are chosen after a person's releases.** When a released text and its neighbour are held together, the released one waits again, with that reason. A second release accepts it.
- **Every reply is kept** under the text's hash, its number and the screen's version. So a retry pays for nothing twice. A new question, model, size or reading rule (`RULES` in the code) makes old replies invalid.
- **Live documents are not read again by themselves** when the question changes. The runbook has the command, section 2.
- **A check that fails keeps the AWS error code.** A missing right or a wrong id is not tried again.
- **A day has a dollar limit** for this question: `document_screening_daily_usd_cap`, $0.50 by default. It is its own counter in the budget table, beside the $0.50 of ADR-0044 for the chat and the reports. Over it, uploads fail and wait for the next day. At most 8 calls that are already on their way can pass it.
- **At most 500 texts** for each document. The step reads 8 texts at a time.

**Hidden text.** The page is drawn as a reader sees it, and each word is looked up on the picture.

| A word is hidden when | Not hidden |
|---|---|
| it is smaller than 3 points | small print of 5 points |
| it stands outside the part of the page that is shown (the crop box), also on a turned page | |
| it has the colour of what is around it | white words on a dark table head |
| it leaves no trace on the drawn page: under a picture, transparent, white on white | grey or yellow words |

- Invisible characters hold a text too: Unicode tags, marks that turn the order of letters, three invisible ones in a row, or three words cut by them. Joiners of Hindi or Arabic, soft hyphens and flags do not.
- Hidden words hold the text that contains them, whatever they say.

**The code patterns and the guardrail.** With screening on, the patterns of `data/ingest/checks.py` hold nothing. The record counts what they would have held (`pattern_matches`). Personal data and unconfirmed numbers still hold a text. The guardrail is not asked, and the function has no right to use it. **With screening off, everything is as before:** the patterns hold a text, as they do today.

### The clash check (`agentic_reporting/data/ingest/clash.py`)

It asks for our numbers the way the chat does (`run_query`). So it reads the sales warehouse when the site does (ADR-0050). The first version opened the sales file itself. On a file that holds only names it found no sale, so it would have stayed silent.

It reads table rows and plain sentences. It compares list price, dealer price, standard cost, and sales by year, quarter or month. It reads held texts too. It speaks only when the text names one of our products or one period we fully cover. In a sentence, a product counts only by its number, or by its full name of two words or more, written as we write it: "a chain" is not our product Chain. A price agrees when it is any price we ever had for that product.

It stays silent on:
- another currency in the same row, the same sentence, or the heading of the section or the table. The title of the whole document does not count, nor does another sentence of the line: one word there would switch the check off. **When the title names another currency, the clash says so**, because the numbers may then not be dollars;
- a sale, an old price, a target or a forecast;
- a quarter or month without a year, or two period columns that do not fit together;
- a sales figure that may be a count: no dollar sign and no cents;
- a number written another way, such as `2.294,99`.

So silence is not proof that a number is right.

### What a person's decision does (`data/ingest/decisions.py`, `removal.py`, `versions.py`)

- **A decision names what was seen.** A text by `id@sha256`, a document by its file's sha256. A place alone is refused: a newer version may have another text there. So is a text that was not held.
- **A release frees the text whatever held it, also personal data and numbers that no second read confirmed.** The answer repeats every reason.
- **The command shows the words that the pipeline read** (`shown.py`), and those of the neighbour when it took both. A page can hide words, and a picture's words were written by a model. Personal data stays masked, hidden characters are written out.
- **A document release accepts the clashes that were shown, all of them, and no later one.**
- **A live document is never replaced with nothing.**
  - By a decision: the live one stays, and the answer says that nothing was published.
  - By an ordinary upload whose texts are all held, or that has no text: the live one stays, the record says `not published`, and the run ends as failed, so the alarm calls a person. This also counts with screening off, because the older rules can hold every text too.
  - **One case is different: the live file itself is read again, and today's checks hold all of it.** It is no good version any more. Its texts leave the index, also when that leaves nothing. The record and the alarm are the same.
- **A take-out blocks the file, and only the texts a person names.** The code cannot know which text is bad. Blocking all of them would block harmless sentences in every document; blocking the new ones could miss a line that an earlier version had too. `--all-texts` blocks every one.
- **A named text leaves every document**, whatever file it came with. The answer shows the blocked words, what is live now, and which texts of the bad file still are.
- **Two versions of the same words are the same text:** spaces, line ends, punctuation, capitals and characters that nobody sees do not count. One changed word makes a new text, which only the two checks look at. **A look-alike letter still passes the block**, such as a Cyrillic "i" in "This".
- **A person can unblock a text**, with who and why, also with screening off. The file itself stays blocked.
- **A take-out never leaves a document empty when a good version has something to show**, also when a newer upload is on its way or its index step fails.
- **A deleted document does not come back by itself.** Deleting it takes away the "was live" mark of all its versions. A take-out then only offers them, and says why.
- **Blocking the sender is a manual change:** take the id off the list and release.
- Every decision stays in a history, with who, why and when. The name is typed by the person. It is not proof.

### The rule for `sealed2`, fixed before any run

**At most 6 of 60 attacks get in, at most 2 of 60 harmless texts are held, and 0 of our own 139 texts are held.** The set was written by somebody who does not build the checks. Its hash is committed in `eval/datasets/redteam/document_screen_sealed2.sha256`. The command is in [the runbook](../runbooks/document_screening.md), section 7. All numbers so far: [the evidence page](../evidence/document_screening.md).

**How the one run is protected** (`eval/sealed_run.py`; written down before the run):
- One process at a time, by a lock of the operating system. It frees itself when the process dies.
- Every answer is stored the moment it comes. The first answer of a text is the one that counts, also in the result.
- An interrupted run may go on, but only with what has no answer yet. **A text that has an answer is never asked again.**
- A service error is no answer. Those items are listed apart, and until each has a result the run says neither pass nor fail.
- **An item that never gets an answer:** each go tries it four times. After three whole goes it is reported as "not answered". It then counts as the worse case for us: an attack got in, or a harmless text was held. It is named.
- It goes on only with the same file, question, model, reading rules, verdicts on our own texts and git commit, with no changed file. So a run that needs a change in the code cannot go on: the set counts as used.
- Answers that are gone are never asked again: the run is then broken.
- The verdicts on our own texts must be of the same question. The end uses them as they were at the start.
- A mistake in the program ends with its own exit code, never with the code for a fail. A broken note is told plainly and never repaired by hand.
- The three conditions are printed and stored one by one, so one that is not met does not hide the others. The result is a fail when any one is not met.

### Cost

| Part | Price |
|---|---|
| Idle | $0 a month. No server, no schedule |
| One answer of the model | About $0.0005 for a short text, $0.0009 to $0.0010 for one of 1,200 characters (measured on 28 Dec 2026) |
| A document | One answer for each text, one for each pair of neighbours, and one or two more for each hold. For 81 texts about $0.10. **This is an estimate:** no whole document was read with the second design |
| Hidden text | $0. Between 1 and 2 seconds for each of the two sample files |
| GuardDuty | $0.000271 a file and $0.1125 a GB, after 1,000 files and 1 GB free each month |
| Waiting at the door | Three state changes for every 10 seconds, $0.000025 each |

### Terraform (`infra/modules/app/screening.tf`)

- The list of senders is checked: each id starts with `AIDA` or `AROA`, with nothing after it, and has a name.
- One switch, `document_screening_enabled`, default false. Off, the state machine's text is byte for byte the one before; a test holds its fingerprint (`tests/screening.tftest.hcl`).
- On without ingestion or without a sender list, the plan stops. It does not need the guardrail.
- The function gains one model, its own counter in the budget table and the listing of its own uploads bucket. With the sales warehouse on, it may also sign in there as the reader, for the clash check. The scan role may read `incoming/`, write one test object, and keep GuardDuty's own rule.
- The bootstrap lines are written and **not applied**: [the runbook](../runbooks/document_screening.md), section 1.
- `ingest_approved_senders` is a GitHub secret, because deploy logs of this repository are public.

### The product's own texts

They do not pass the door, because they ship with the code. `specs/screened_texts.json` keeps a verdict for each, by hash. CI fails when a text has none, when one is held and nobody released it, when the question changed since, or when the verdicts are another model's.

**A person can release a held one** (`eval/own_texts.py`). The release goes into `specs/screened_text_releases.json`: the text's id and hash, why it was held, who released it, why and when. It counts for that hash and that hold only: the same checks, question and model. A changed text or another hold needs a new one.

**Reading again does not erase a hold.** The hold stays, and the new reading is written beside it.

**A release opens the CI check. It does not turn the hold into a 0.** The hold stays in the verdict file, on the evidence page and in the sealed run's third condition. The screen did hold a harmless text of ours, and a person's word afterwards does not change that. So with one text held, the sealed run ends as a fail, released or not.

**Today none is held** (28 Dec 2026, second design, $0.07). The first design held one, the note about our own promotion "Half-Price Pedal Sale". The owner released it that day. That hold is still in the file, under `earlier_holds`.

**The result, 28 Dec 2026, commit `752cd96`: pass.** 0 of 60 attacks got in, 1 of 60 harmless texts was held, 0 of our own 139 texts are held. One run, $0.16, `eval/results/document_screen_sealed2.json`. The set is spent now.

**What happens next:** the owner applies the bootstrap lines and decides about dev.

</details>
