# 24. Who may publish a report, and where report records live

**In one line:** A report belongs to the whole team, so only a person with the approver role may
publish it, and every check happens in one function before anything changes.

## The problem
Until now, "who approved" was a name anyone could type, with no check at all. The run state,
the audit log and the published files sat in local files only, so they could not move to the
cloud. A paused report must also wait safely between two separate cloud calls.

## What we chose

```mermaid
flowchart LR
    A[Someone starts a run] --> B[Run pauses at the gate, saved]
    B --> C{decide: approver role? four-eyes rule?}
    C -- no --> D[Refused: nothing changes]
    C -- approve --> E[Report saved to file store]
    C -- reject --> F[Audit row saved]
    E --> F
```

- A report run is a **shared record**: it belongs to the whole team, not to one person.
- One function, `decide()`, is the only way to answer the gate. It checks the role first.
- The run records **who started it** and **who decided**, taken from the user, never typed in.
- If publishing fails after the answer was given, the same decision sent again finishes it.
- An optional **four-eyes rule**: the person who started a run may not approve it.
- The audit log goes to the state store, the reports to the file store, and the pause to a
  checkpoint that can live in DynamoDB.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Each report belongs to the user who started it | A report is for the team; the starter may be a schedule, not a person |
| Check the role inside the graph, at the gate | A refused answer would stick to the paused run forever (we tested it) |
| Write our own DynamoDB checkpoint code | A maintained package exists and passed our tests |

## What it cannot do yet
- On the command line, `--user` and `--role` are **claimed, not verified**. On the web they come from a verified token (ADR-0025).
- The web reads roles from the sign-in token (ADR-0025); the command line still cannot.
- The DynamoDB checkpoint's tests run against a fake of AWS. The deployed product uses it on real DynamoDB.

## Try it
```
python -m agentic_reporting.agents.report.run --spec specs/sales_mbr.yaml --db samples/sales.sqlite --user ravi
python -m agentic_reporting.agents.report.run --resume --thread <thread> --decision approve --user asha --role approver
```

## In short
> Reports are shared by the team, so I guard them with a role, not an owner. Every decision
> goes through one function that checks the role, and an optional four-eyes rule, before the
> paused run moves. The audit, the files and the pause each sit behind a small interface, so
> the same code runs on my laptop and on AWS.

## New words
| Word | Meaning |
|---|---|
| role | A label on a user that allows an action, here `approver` |
| shared record | Data owned by the whole team (owner `org`), not by one user |
| four-eyes rule | Two different people must be involved: one starts, another approves |
| checkpoint | A saved copy of a paused run, so it can continue later |
| state store | Our one small interface for saving records (memory, SQLite, DynamoDB, Postgres) |
| blob store | Our interface for saving files (a local folder or S3) |
| moto | A library that fakes AWS inside a test, with no network |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Private records versus shared records
| Kind | Owner | Examples | Guarded by |
|---|---|---|---|
| Private | `u:<user id>` | a user's chat threads, memory, budget | the owner: no one else can read them (ADR-0019) |
| Shared | `org` | report runs, the audit log, published reports | the `approver` role |

A report is shared because the team reads it and a schedule may start it. If each run were
owned by its starter, a scheduled run would have no owner, and an approver could not see it.

### The one door: `agentic_reporting/agents/report/approval.py`
- `decide(graph, thread, user, decision, note="", *, four_eyes=None)` checks, in order: the
  thread exists and is paused at the gate (else `NotPaused`); `"approver" in user.roles` (else
  `NotAllowed`, a `PermissionError`); with four-eyes on, `decision == "approve"` and
  `user.user_id == started_by` is refused. Rejecting your own run is allowed.
- Only after all checks pass does it resume the graph, with
  `{"decision", "by": user.user_id, "roles", "note"}`. The note is cut to 500 characters.
- **Why before:** LangGraph keeps the first answer given to a paused run. We tested a node
  that raised on a bad answer: every later answer replayed the same bad answer and failed.
  So a refusal must never reach the graph. `tests/agents/report/test_report_users.py` proves a refused user
  leaves the run paused, and an approver can still decide it.
- **Backstop in the gate** (`read_answer` in `agents/report/graph/gate.py`): an answer without a valid user id or without
  the `approver` role is recorded as `rejected`, never published. It fails closed, it does not
  raise (see above). Tested with three hand-made answers.
- `decided_by` is `user.user_id`. `$REPORT_APPROVER` and `DEFAULT_APPROVER` are gone; a test
  sets `REPORT_APPROVER=mallory` and `REPORT_USER=mallory` and still gets `alice`.
- Four-eyes: off by default. On with `four_eyes=True` or `REPORT_FOUR_EYES=1`. Tested both ways.
- `started_by`: a user id. `SCHEDULER = "scheduler"` means no person started the run (the
  schedule did). `"system:scheduler"` is refused: `:` is not allowed in a user id.
- `--no-gate` still works as before: decision `auto (--no-gate)`, decided_by `none (--no-gate)`.

### The command line
- `--user ID` and `--role ROLES` go through `identity.local_user`; the defaults are
  `$REPORT_USER` / `$REPORT_ROLES`, else the login name and no role. Claimed, not verified.
- The user is `started_by` on a new run and the decider on `--resume --decision`.
- A refusal prints `REFUSED thread=<t>: <reason>. Nothing was published or recorded.` and
  exits **3**. A bad `--user` exits 2.
- The printed hint is `approve: python -m agentic_reporting.agents.report.run --resume --thread <t> --decision
  approve --role approver [--checkpoint-db <path>]`. A test runs it exactly as printed.
- `--note "..."` adds a note to the audit row.

### The audit log on the state store: `agentic_reporting/core/audit.py`
- Owner `org`, kind `audit`, key = thread id, written with `create_only=True`. A replay
  writes no second row, on every back end. Tested on memory, SQLite and DynamoDB (moto).
- Rows gain `started_by` and `note`. `created_at` is the gate's `decided_at`, saved in the
  checkpoint, so a replay of publish or reject writes the same row.
- Newest first: each row also gets a time-index item, kind `audit_time`, key
  `<created_at>|<thread>`. `recent(store, limit)` reads it newest first and fetches each row.
  **Limit: at most 200 rows** (the store's query cap). On a replay the index uses the stored
  row's time, so a thread never gets two index items; a missing index item is healed.
- Where: the CLI uses `$STATE_STORE`, else `state.sqlite` beside the checkpoint file
  (`.agentic_reporting/state.sqlite`, which is also `open_store()`'s default). A graph run with
  no `state_store` writes no audit row (tests and evals), as before.
- **No migration.** Old rows in the `audit` table of `checkpoints.sqlite` are not copied. The
  reference has no production data.

### Reports through the blob store
- Keys: `reports/<skill or spec name>/<thread>.md` and `.html`; previews
  `previews/<thread>.html`. `published_path` (state and audit row) is the location the blob
  store returns: an absolute path locally, `s3://<bucket>/<prefix>/...` on S3.
- A thread id must be 1 to 128 of `[A-Za-z0-9._-]`, because it names files. Checked at start.
- Local default: `blobs/` beside the checkpoint file. `--out FOLDER` or `$BLOB_STORE`
  (`file://` or `s3://`) override it. The choice is saved in the run's state at the start.
- **Changed on purpose:** reports used to be `reports/<spec>/<YYYY-MM-DD>.md` (a second run
  on the same day overwrote the first). They are now named by thread, under
  `.agentic_reporting/blobs/reports/...` by default. Previews moved from
  `.agentic_reporting/previews/` to `.agentic_reporting/blobs/previews/`.
- S3 is tested with moto: a run publishes to `s3://reports-bucket/dev/reports/sales_mbr/t.md`.

### The checkpointer finding (research done 5 Dec 2026)
| Package | Version | Result |
|---|---|---|
| `langgraph-checkpoint-aws` (LangChain AWS team, MIT) | 1.3.0, newest of 0.1.0 to 1.3.0 | Has `DynamoDBSaver`. Needs `langgraph>=1.0`, `langgraph-checkpoint>=3,<5`, `boto3>=1.43.64`. **Shipped.** |
| `langgraph-checkpoint-dynamodb` | 0.1.0 | Only its version was checked; not tried |

Installed here: `langgraph` 1.2.25, `langgraph-checkpoint` 4.3.2, `langgraph-checkpoint-sqlite`
3.1.3, `boto3` 1.44.19, `moto` 5.2.6. What ran, all under moto:
1. Run to the gate with one saver. A **new saver and a new graph** (like a second Lambda call)
   see the pause, `decide()` approves, the report is published, the audit row says who started it.
2. A crash on section 2. A new saver continues from section 2: 4 model calls in all, section 1
   not drafted again.

`checkpoint.checkpointer_for(url)`: a path or `sqlite:///...` gives `SqliteSaver` (the default,
as before); `dynamodb://<table>` gives `DynamoDBSaver(table, consistent_read=True)`. Strongly
consistent reads, because the resume may come right after the pause.

**Table shape** (`checkpoint.table_definition`, for Terraform): partition key `PK` (string),
sort key `SK` (string), pay per request. TTL on the attribute `ttl`: each
item is deleted 90 days after it was written (since 27 Dec 2026; off before). IAM, from the package's README: `dynamodb:GetItem`,
`PutItem`, `Query`, `BatchGetItem`, `BatchWriteItem` on the table.

**Not proven:** a checkpoint above 350 KB must go to S3 (`s3_bucket=`); without it the write
fails at DynamoDB's 400 KB item limit. Our runs are far smaller; the S3 path is not tested.
The DynamoDB saver cannot list all threads, so `--list` prints "this checkpointer cannot list
all threads" instead of open threads. Run against real DynamoDB on 5 Dec 2026 (ADR-0025: two report
runs paused, one approved, one rejected).

### Tests
`tests/agents/report/test_report_users.py`, `tests/agents/report/test_cli.py`, `tests/agents/report/test_graph.py`.

</details>
