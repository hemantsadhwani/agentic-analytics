# 11. How do I rebuild this in a company?

**In one line:** Swap the free parts for company tools, build in order, keep five habits.

## The idea
This build uses a public sample database and small, pay-per-use AWS parts.
The design is meant to outlive them, but the swaps below are a plan: most are not built here.
Swap each part for your company's tool.
Build in the order below.
Each step is useful alone, and makes the next one safer.

## Picture

```mermaid
flowchart LR
    A[Agree the metrics] --> B[Read-only access]
    B --> C[One report with checks]
    C --> D[Golden set and CI]
    D --> E[Pick the model by test]
    E --> F[Chatbot for a small group]
    F --> G[Login and row security]
    G --> H[Monitor and grow the tests]
```

## How it works here

| Here | In a company |
|---|---|
| SQLite sample warehouse | Snowflake, Redshift, BigQuery, Databricks, Postgres |
| `specs/metrics.yaml` | your semantic layer (dbt, Cube, LookML) |
| Run state and audit in SQLite or DynamoDB | Postgres or DynamoDB, append-only for the audit |
| Bedrock Gemma in Mumbai | your approved model and region, chosen by the benchmark |
| Serverless AWS in Mumbai (`infra/`) | your own cloud account and region |
| Golden sets: 5 reports, 34 chat questions | hundreds, grown from real (anonymised) questions |

The five habits: decide in code, give the model the smallest job, check its output,
ask or refuse when unsure, and record everything.

## Try it

```
python -m eval.report_eval --fake
```

## Common mistakes
- Building the chatbot before "revenue" means one thing. Nothing else works until then.
- Opening it to everyone before login and row-level security are in place.

## New words

| Word | Meaning |
|---|---|
| SQLite | A small database kept in one file. |
| DynamoDB | AWS's pay-per-use database for small records. |
| Postgres | A popular, free, full-size database. |
| semantic layer | A company's shared definitions of business numbers. |
| audit | A record of every decision: who, what, when. |
| append-only | New records can be added, but old ones cannot be changed. |
| golden set | Inputs with known correct results, used as a test. |
| CI | Continuous integration: tests that run on every push. |
| benchmark | Running real models on a golden set and measuring accuracy and cost. |
| serverless | Cloud code that runs only when called, and costs nothing when idle. |
| row-level security | The database shows each user only the rows they may see. |
| read-only | Can look, cannot change. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

This build uses small, free pieces so anyone can run it on a laptop. The design does not depend
on them. Here is what to swap, and the order to do it in.

**Built or planned.** Built and running here: the DynamoDB state, the sign-in with groups, the
containers. Not built: another warehouse, checkpoints in Postgres, a semantic-layer import.

### What to swap

| Here | In an enterprise | Why the design survives the swap |
|---|---|---|
| SQLite sample warehouse | Snowflake, Redshift, BigQuery, Databricks, Postgres | **Not built, and the largest piece of work.** The ideas carry over; the code is SQLite's today: the prompt asks for SQLite SQL (`sql_writer.py`), weeks use `strftime` (`timeframe.py`), and the table allow-list is SQLite's authorizer (`data/query.py`). It needs one warehouse interface, the SQL dialect of the engine, and roles and grants in place of the authorizer |
| `specs/metrics.yaml` | your semantic layer (dbt, Cube, LookML) | the linker needs names, expressions, synonyms, owners: export them |
| `specs/entities.yaml` value index | a value index refreshed with each data load | same lookup, bigger; keep the "listed columns only" rule |
| report specs in git | the same, with owners per spec and pull-request review | already code |
| LangGraph checkpoints in SQLite (a laptop) or DynamoDB (AWS) | the same, or LangGraph with Postgres | same graph, different saver. Postgres is not built here |
| audit table / JSONL file | append-only table or ledger, shipped to the log platform | same fields |
| `--user` / `--role approver` (claimed) | single sign-on that puts the approver role in the token | `approval.decide` already checks the role; only where the `User` comes from changes |
| Bedrock Gemma in Mumbai | your approved model and region, chosen by the benchmark | the provider interface hides the vendor |
| one Docker image on Lambda | ECS or Kubernetes in a private network | the same image also ran on ECS Fargate ([evidence](../evidence/service_on_ecs.md)); files for Kubernetes would be new work |
| golden sets of 2 reports and 22 questions | hundreds, grown from real (anonymised) questions | same eval code |

### The order to build it

Do these in order. Each step is useful on its own, and each makes the next one safer.

1. **Agree the metrics.** Write the 10 to 20 numbers people argue about, with owners. Nothing
   else works until "revenue" means one thing.
2. **Read-only access.** A role that can only `SELECT`, on a replica, with personal data
   removed or masked.
3. **One scheduled report**, spec as code, with the number checker and a human gate. This earns
   trust: people see every number traced.
4. **Golden set and CI.** Write down what "correct" is before changing anything else.
5. **Choose the model by benchmark**, in your region, at your prices.
6. **The chatbot**, for a small group, with the ask-don't-guess rules strict at first.
7. **Identity and row-level security** before anyone outside that group uses it.
8. **Monitoring**: cost per answer, refusals, clarifications, answers corrected by users. A
   rising "not understood" rate tells you which synonyms to add.
9. **Grow the golden set** from real questions every month.

### Questions to settle with your company first

* Where may this data be processed (which country, which cloud region)?
* Which model providers are approved, and do they keep or train on your data?
* Who owns each metric definition?
* Who may approve a report, and is that approval recorded today?
* What is the budget per month, and who is alerted when it is near?
* What happens when the bot is wrong: who is told, and how is the fix tested?

### The five habits to keep, whatever you swap

1. **Decide in code** whatever can be decided in code.
2. **Give the model the smallest job** that still needs a model.
3. **Check its output with code** before a person sees it.
4. **Ask or refuse when unsure.** Never guess with numbers.
5. **Record everything**, and keep the evidence next to the claim.

</details>

Next: [12. RAG: the architecture decisions](12-rag-decisions.md) · [Guide index](README.md) · [Glossary](glossary.md)
