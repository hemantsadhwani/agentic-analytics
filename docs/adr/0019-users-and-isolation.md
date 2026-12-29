# 19. How do we keep one user's data away from another's?

**In one line:** Every stored item has an owner, and no store method can read across owners.

## The problem
Many people will share one copy of the product.
Asha must never see Ravi's chat history, even through a bug.
The usual bug is a query that forgets "only this user's rows".
We want that mistake to be hard to write.

## What we chose

```mermaid
flowchart LR
    A[A person uses the product] --> B[User id and roles]
    B --> C[Owner name for this user]
    C --> D[Every store call takes the owner first]
    D --> E["The store reads one owner's part only"]
    D --> F["Shared company records, guarded by roles above the store"]
```

- A user has an id and known roles. Today the only role is approver.
- A user's owner name is "u:" plus the id. Shared records use the owner "org".
- An id cannot hold ":", so nobody can fake "org" or another user's owner name.
- Every store method takes the owner first. There is no "read everything".
- There are no ready-made accounts and no default passwords.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A user field in each record, filtered per query | One forgotten filter leaks data |
| One table per user | Thousands of tables, and a change for each user |
| Row-level security in Postgres | Works in Postgres only, not in DynamoDB |

## What it cannot do yet
- On the command line, a user only claims a name. Setting one variable makes you Ravi.
- A bug in the code that chooses the owner would break the isolation.
- Only report decisions check a role. Other code that passes "org" reads shared records.

## Try it
```
pytest -q tests/core/test_identity.py tests/core/test_store_contract.py -k "isolated or org or bad_names"
```

## In short
> "The owner is the partition. Every store method takes the owner first, so no query can
> forget the user filter. A test writes the same key as two owners and proves each reads only
> their own, on memory, SQLite, DynamoDB and Postgres."

## New words
| Word | Meaning |
|---|---|
| store | The code that saves and reads the product's data |
| owner | Whose item it is: one user, or the whole company ("org") |
| partition | A walled-off part of the data; one read sees one part only |
| role | A permission, such as approver: may publish a report |
| method | One action a store offers, like get or put |
| row-level security | A Postgres feature that hides rows by user |
| Postgres, DynamoDB, SQLite | Three databases: a server, an AWS service, a single file |
| claimed, verified | Typed in by the user, or proven by a sign-in |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

**Status:** accepted · 2026-12-05

**Original title:** ADR-0019: Users, owners, and isolation: the owner is the partition

### Context
Until now the product had one user: whoever ran it. A report run, a chat question and the
audit row all belonged to "the machine". The next steps add saved questions, chat history
and per-person limits. Many people will share one deployment. Two questions follow:

* **Who is asking?** Every stored record needs an answer.
* **Who may read what?** Asha must never see Ravi's chat history, even through a bug in one
  query.

The usual failure is a query that forgets its `WHERE user_id = ...`. One missed filter, and
one user reads another's rows. We want a design where that mistake is hard to write.

### Decision
**Every stored item has an owner, and the owner is the partition. Every store method takes
the owner first. No method reads across owners.**

#### Who a user is
`agentic_reporting/core/identity.py`:

* `User(user_id, roles, name)`, frozen. `user_id` is a stable id: in the cloud it will be the
  sign-in service's subject id. It is 1 to 128 characters from `A-Z a-z 0-9 . _ @ + -`,
  starting with a letter or digit. No `#`, `/`, `:` or spaces: those are key separators in
  the stores. A bad id raises `ValueError`.
* `roles` holds known roles only. Today there is one: `approver` (may publish a report at
  the gate). An unknown role raises `ValueError`.
* There are no seeded accounts (no `admin1`, no default password).

#### Who owns a record
* `owner_of(user)` returns `"u:<user_id>"`: that user's own records.
* `ORG = "org"`: records the whole organisation shares, such as report runs and the report
  audit.
* A user id cannot hold `:`, so no user id can produce `"org"`, and no user can forge
  another user's owner string. A user named `org` gets the owner `u:org`.

#### No method reads across owners
The state interface (ADR-0020) has six methods: `put`, `get`, `query`, `delete`, `add`,
`nearest`. Each one takes `owner` first, and each back end uses it as the partition:

| Store | How the owner partitions |
|---|---|
| Memory | part of the dict key |
| SQLite, Postgres | first column of the primary key; every statement has `owner = ?` / `%s`, as a parameter |
| DynamoDB | the partition key `pk`; a `Query` can only read one partition |

There is no `scan`, no "list all owners", no admin read. A feature that needs data from
two owners must make two calls, each with an owner it is allowed to use. That decision sits
in one visible place, above the store.

`check_names()` checks the owner (`org` or `u:<valid id>`), the kind and the key before any
back end touches storage. A bad name fails the same way everywhere.

#### Shared records and roles
Records under `org` are readable by any caller that passes `"org"`. The store does not
decide who may do that. Role checks sit **above** the store: for example, "only an
`approver` may write the publish decision". **Not built yet:** no code calls the stores or
checks roles today. The next packages wire the report audit, chat history and rate limits to
them, with the role checks.

#### Claimed vs verified
* **Command line:** `local_user()` takes the id from its argument, else
  `$REPORT_USER`, else the operating-system login name (lowercased, unsafe characters made
  `-`). Roles come from the argument or `$REPORT_ROLES`. This identity is **claimed, not
  verified**: anyone at the keyboard can type any name and any role. That is fine for a tool
  on one's own laptop, and nothing more.
* **Web (built, ADR-0025):** the web layer verifies a sign-in token and builds the same `User`
  from its subject id and groups. Code below that point did not change.

### Tested
* `tests/core/test_store_contract.py::test_owners_are_isolated`: two owners write the same kind
  and key. Each reads only their own through `get`, `query`, `nearest` and `add`. Deleting as
  B leaves A's item. It runs against memory, SQLite, DynamoDB (moto) and Postgres (when a
  server is given; see ADR-0020 for which ran where).
* `test_org_is_its_own_owner`, `test_bad_names_refused` (bad owners, kinds and keys, every
  method family).
* `tests/core/test_identity.py`: good and bad ids, roles, `owner_of` cannot give `org`, the order
  of `local_user`, login-name cleaning.

### Rejected
* **A `user_id` field inside each record, filtered in each query.** One forgotten filter
  leaks data. With the owner as the partition there is no query without it.
* **One table or file per user.** Isolation by construction, but thousands of tables, and a
  migration per user. The partition key gives the same isolation in one table.
* **Row-level security in Postgres.** Good, but Postgres only. DynamoDB and the local stores
  would need a second mechanism. The owner argument works the same on all four.

### Known limits
* **Identity on the command line is claimed.** `$REPORT_USER=ravi` makes you Ravi.
* **Isolation is enforced in application code.** A bug in the code that *chooses* the owner
  (for example, taking it from a request field instead of the verified token) would defeat
  it. The store guarantees only that one call reads one owner.
* **An option for the cloud session, not built:** an IAM policy condition on DynamoDB's
  partition key (`dynamodb:LeadingKeys`) can limit a role to items whose `pk` matches the
  signed-in user. Then even buggy application code could not read another partition. This
  needs per-user credentials (for example Cognito identity pools), so it is a decision for
  that session.
* Anyone who can call the store with `"org"` can read shared records. Role checks above the
  store are not built yet.

### How to run it
```
pytest -q tests/core/test_identity.py tests/core/test_store_contract.py -k "isolated or org or bad_names"
python -c "from agentic_reporting.core.identity import local_user, owner_of; u = local_user(); print(u, owner_of(u))"
REPORT_USER=asha REPORT_ROLES=approver python -c "from agentic_reporting.core.identity import local_user; print(local_user())"
```

</details>
