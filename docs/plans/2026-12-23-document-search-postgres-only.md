# Plan: the document search runs on Postgres only, live on dev and prod

> **Replaced on 23 Dec 2026, before anything was built.** The document search moves to Amazon S3 Vectors instead:
> no private network, no waking time, and no charge by the hour. This page is kept to show the choice that was not taken.

**Size:** risky (a database, a private network, permissions, live data)
**Date:** 2026-12-23
**Status:** the owner decided on 23 Dec 2026 to remove SQLite from the document search. The build and its cost wait for a yes.
Replaces the "not deployed" part of ADR-0040; the ADR changes when this is live.

## Goal
One document index, in Aurora Serverless v2 with pgvector, for each environment. No SQLite path for documents in the code, the image, the upload
pipeline or the tests.

## Design

```mermaid
flowchart LR
    C[Chat] -->|question and its vector| S[Search function, private network]
    U[Upload pipeline] -->|chunks and their vectors| S
    D[Deploy] -->|the product's own chunks| S
    S -->|short-lived AWS sign-in, no password| P[(Aurora Serverless v2 with pgvector)]
```

- **The database is private.** Private subnets, no public address. Only the search function can reach it.
- **The chat stays outside the network.** Inside, it would need a NAT gateway for the models, which bills every hour.
- **The callers make the vectors**, so the search function needs no internet.
- **The deploy fills the index**, before the new version takes questions. A failed fill stops the deploy.
- **The pipeline writes its rows in one transaction.** The index file in S3, the copy step and the five-minute wait all go.

## Cost (Mumbai prices, read 23 Dec 2026)

| Per environment | Per month |
|---|---|
| Asleep | storage only, $0.11 per GB: cents for our set |
| Awake at the smallest size (0.5 units) | $0.09 an hour; about $5 at 2 hours a day |
| If it never slept | about $66 at the smallest size; about $131 at the cap of 1 unit |

It sleeps after 5 minutes without a connection. Waking takes about 15 seconds, and 30 or more after a day asleep (AWS documentation).
Opening the page wakes it, and the page says so if a question arrives first. An alarm watches the hours awake.

## Steps
1. Search function and its client; the pipeline and the deploy write to Postgres. Delete `DocIndex`, `remote_index` and the S3 index file.
2. Tests and evals that used the SQLite index run on Postgres. CI already starts one.
3. Terraform: network, database, function, alarm. The owner applies the new permission lines in `infra/bootstrap`.
4. Dev: fill, golden questions, every chip, an upload and a delete, a question on a sleeping database.
5. Prod, after a separate yes. Rollback: the previous release still carries its own index.
6. ADR, guides, study page and interview line change when it is live.

## Proof
Contract tests and golden questions on Postgres in CI; 14 of 14 in the top 5 on dev; `grep` finds no SQLite document index.

## Out of scope
The sample warehouse and the forecast store are also SQLite files on prod. They need their own plan.
