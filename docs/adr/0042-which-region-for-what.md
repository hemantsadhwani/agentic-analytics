# 42. Which AWS region holds what?

**Status:** chosen 23 Dec 2026.

**In one line:** The app, the users' data and the document search stay in Mumbai; a model may live elsewhere when Mumbai does not have it.

## The problem
Mumbai is not the cheapest region, and not every model is there.
Moving a part saves money sometimes, and adds waiting time every time.
We need one rule, so each choice is not a new debate.

## What we chose

```mermaid
flowchart TD
    A[A new part] --> B{Does a law or contract fix the place?}
    B -- yes --> C[That region]
    B -- no --> D{Does it hold or search user data?}
    D -- yes --> E[Mumbai, beside the app]
    D -- no --> F{Is it a model that Mumbai lacks?}
    F -- yes --> G[Asia Pacific first, then elsewhere]
    F -- no --> E
```

- **Law first**, then users, then data beside the app. Price comes last.
- **Mumbai:** the app, the stores, the graph, the document search, the main models.
- **Virginia:** the tuned question reader only. Its kind of model can be hosted there and not in Mumbai.
- **Tokyo:** nothing today. AWS's managed reranker lives there; we use it only if a test shows we need it.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| The document search in Tokyo | S3 Vectors costs the same there, and each search waits longer |
| Everything in the cheapest region | The users are in India, and every click would cross the world |
| One region, no exceptions | We would lose the tuned reader |

## What it cannot do yet
- No second region takes over if Mumbai fails.

## In short
> "Data and search sit beside the app in Mumbai. Only a model may live elsewhere. We checked Tokyo for
> the document search: the price is the same, and it is 75 milliseconds further away."

## New words
| Word | Meaning |
|---|---|
| region | A group of AWS data centres in one place |
| reranker | A model that sorts search results again, by reading them |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

| Measured or read on 23 Dec 2026 | Mumbai | Tokyo | Virginia |
|---|---|---|---|
| Round trip from a laptop in India | 36 ms | 111 ms | 241 ms |
| S3 Vectors, per 1,000 queries | $0.0027 | $0.0027 | not needed |
| Aurora Serverless, per capacity unit an hour | $0.18 | $0.15 | $0.12 |

- The deploy role is denied every action outside Mumbai (`DenyOutsideTheRegion`), except IAM, STS and CloudFront.
- A running function may call models in the other Asia Pacific regions only through an `apac.` profile, and in
  Virginia only our own tuned model (`infra/bootstrap/boundary.json.tftpl`).

</details>
