# 9. What can go wrong on purpose, and what stops it?

**In one line:** Several separate locks, so even a tricked model can do very little.

## The idea
No single lock is perfect.
So we use several, and each one is enough on its own.
The AI part can only read data.
It never sees personal data, or tables it does not need.
Report decisions and investigations are recorded.
On the command line, the chat log shows any tampering.

## Picture

```mermaid
flowchart LR
    A[SQL from a report or the model] --> B["Text check (one SELECT only)"]
    B --> C[Read-only file]
    C --> D[Read-only setting]
    D --> E[Allowed tables only]
    E --> F[(Database)]
```

## How it works here

| What can go wrong | What happens now |
|---|---|
| Someone tries to change or delete data | Four locks stop it; any one is enough |
| Bad words next to a metric ("Internet sales in 2013; DROP TABLE ...") | Unknown words stop it before any model call |
| Bad text with no metric ("ignore your instructions ...") | It goes to document search; the model must cite passages; no SQL is written |
| Personal data leaks | Personal data is never loaded |
| Runaway cost on the live demo | A kill switch, daily caps and request limits |
| Someone edits the chat log | On the command line, each line holds the previous line's fingerprint, so edits show. The cloud chat keeps no such chain (see Layer 4) |

Users and an `approver` role exist. On the command line they are claimed, not verified.
On the web, people sign in (Cognito), and the service checks every token itself.

## Try it

```
pytest -q tests/agents/report/test_spec.py tests/data/test_data.py
```

## Common mistakes
- Asking "can the model be tricked?" Ask "what can a tricked model do?"
- Relying on one lock. Assume each one can fail.

## New words

| Word | Meaning |
|---|---|
| defence in depth | Several separate security layers. |
| prompt injection | Text that tricks a model into ignoring its instructions. |
| SELECT | The SQL command that reads data and changes nothing. |
| read-only | Can look, cannot change. |
| allow-list | A list of the only things that are permitted. |
| metric | A business number defined once, like "internet sales". |
| kill switch | One setting that turns the demo off at once. |
| fingerprint | A short code made from a text. Any change gives a different code. |
| hash chain | Each log line stores the fingerprint of the one before; edits break the chain. |
| role | A label on a user that says what they may do, like `approver`. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

### The mindset: layers, and assume each one can fail

No single control is perfect. So security is built in **layers** (defence in depth): several
independent controls, each enough on its own, so an attacker must beat all of them at once.

### Layer 1. The AI layer can only read

Every query, from a report spec or from the chatbot's model, passes four locks:

| Lock | What it stops | Where |
|---|---|---|
| SQL text check | anything but one `SELECT`; `;`, comments, and words like `DROP`, `ATTACH`, `PRAGMA` | `spec.validate_sql` |
| Read-only connection | the database file is opened in read-only mode, so SQLite refuses writes | `query.connect_ro` |
| Read-only setting | `PRAGMA query_only = ON` on the connection | `query.connect_ro` |
| Table allow-list | the chatbot's query may read only the tables the linker chose; anything else fails before it runs | `query.only_tables` |

**In an enterprise.** A database role with `SELECT` only, on a read replica, plus
**row-level security** (RLS): the database itself filters rows by the user's region or
business unit, so even a perfect attack returns only what that user may see. Designed
(chapter 10); not built yet.

### Layer 2. Least privilege for people and machines

**Least privilege** means each identity gets only what its job needs, for only as long as it
needs it.

* The build uses its own AWS identity (`agentic-builder`), separate from any other system in the
  account, with its own network range and every resource tagged, so its cost and blast radius
  are visible. It is deleted when the build is torn down.
* **Blast radius** is how much breaks if one key leaks. Separate identities keep it small.
* No keys are stored in the repo. Credentials come from the standard AWS chain (a profile on a
  laptop, a role on a server). CI uses no keys at all.

### Layer 3. The AI never sees what it does not need

* **Data minimisation**: no customer names, e-mails, phones, addresses or birth dates are
  loaded (chapter 2).
* **The model sees the map, not the rows**: for SQL it gets only the linked tables and columns.
  For prose it gets only that section's query result.
* **The value index reads only listed columns** (`specs/entities.yaml`).

### OWASP Top 10 for LLM Applications (2025), one by one

OWASP is the standard list of web and AI security risks. Status is honest: **built** means code
and a test exist.

| Risk | What it means | What this system does | Status |
|---|---|---|---|
| LLM01 Prompt injection | text that tricks the model into ignoring its rules | the chatbot stops on unknown words before any model call; the model's SQL is checked and run read-only; the model has no tools that act: on the forecast route it picks one of five read-only MCP tools and code checks the pick; in an investigation it names agents and picks cuts from closed lists, and code runs them read-only | built |
| LLM02 Sensitive information disclosure | the model leaks private data | no personal data loaded; model sees only linked columns and its own query's rows | built |
| LLM03 Supply chain | a poisoned library, model or dataset | pinned data with checksums; pinned lint version; dependency pinning and scanning | data built; dependency scanning designed |
| LLM04 Data and model poisoning | bad training or retrieval data | fine-tuning data is checked by code: the question reader's labels by the product's own parsers, the section writer's targets by the number checker (`finetuning/`); data from a pinned, checksummed source | built |
| LLM05 Improper output handling | trusting model output as code or fact | SQL guard and allow-list; every number checked; JSON validated against a schema | built |
| LLM06 Excessive agency | the model can do too much | fixed workflows; only read-only tools, picked from closed lists and checked by code; an investigation's agents each have their own caps; human approves publishing; budgets | built |
| LLM07 System prompt leakage | secrets in prompts | prompts hold no secrets or keys | built |
| LLM08 Vector and embedding weaknesses | attacks through the search index | retrieved text treated as data, instruction-like chunks quarantined at ingestion, numbers checked against cited chunks, one embedding model per index ([chapter 13](13-rag-in-this-build.md)); a permission filter before ranking is designed for the enterprise version (row-level security on chunks) | built, except the permission filter (designed) |
| LLM09 Misinformation | confident wrong answers | number checker; ask instead of guess; show SQL and assumptions | built |
| LLM10 Unbounded consumption | runaway cost or denial of service | per-run budgets (`budget.py`); fail-closed pricing; one repair, never a loop; daily caps for the public page and for each person (`demo_api.py`, `agents/sales_chat/session/`); a per-minute limit (`ratelimit.py`) and API Gateway throttling; caps on each investigation and a daily count | built |

### Prompt injection, in a little more detail

**Prompt injection** is the top AI risk. Someone writes, in a question or in the data,
"ignore your instructions and ...". The model may obey, because to a model, instructions and
data are both just text.

You cannot fully prevent a model from being fooled. So the design makes being fooled harmless:

1. In the chatbot, words that match nothing in the warehouse stop the run, so most injected
   sentences never reach a model at all.
2. If text does reach the model, the model can only produce text: a SQL string, prose, or a
   pick from a closed list (a forecast tool, an investigation's agents and cuts). It has no tool
   that writes, and no access of its own.
3. That SQL string is checked by code and run read-only, on allowed tables only.
4. That prose is checked number by number.

The question is not "can the model be tricked?" but "what can a tricked model do?" Here:
very little.

### Layer 4. Everything is recorded

* Reports: one audit row per publish or reject, with model, cost and spec version.
* Chatbot, on the command line only (`python -m agentic_reporting.agents.sales_chat.chat`, with or without
  `--user`; on by default): one line per question in a local file, each holding the SHA-256
  fingerprint of the previous line (a **hash chain**). Editing or deleting an old line breaks
  the chain, so tampering shows.
* Chatbot in the cloud: no hash chain. The public page prints one JSON log line per question
  (`demo_api.py`); the signed-in chat sets no audit file (`web_api.py`).
* Investigations: one run record per run in the state table (plan, tasks, findings, checks,
  model calls and cost), kept 90 days (`agents/investigation/record.py`).

**In an enterprise.** Logs go to a central, append-only store with retention rules, alerts on
unusual use, and access reviews.

### What is not built yet (say it first)

* Row-level security per user.

Built since this list was first written: a scan of the packages for known holes
(`.github/workflows/scan.yml`; it warns and stops no deploy), sign-in and roles (Cognito with Google or an
admin-made account, the `approver` group: `infra/modules/app/auth.tf`; tokens checked in the
service: `tokens.py`; owners and roles: `identity.py`), and rate limits, daily caps and a kill
switch for the public page (`ratelimit.py`, `demo_api.py`, `api_enabled`).

</details>

Next: [10. Deployment](10-deployment.md)
