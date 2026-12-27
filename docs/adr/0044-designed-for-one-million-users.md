# 44. How is it designed for one million users and still almost free when idle?

**Status:** chosen 27 Dec 2026. The first part is built and tested offline; on dev and prod: not yet.
What runs only at full size is built or designed, and is not run ("What it cannot do yet").

**In one line:** The same serverless code runs at two sizes, and one setting picks the size.

## The problem
A company needs room for a million users. A public demo needs a bill near zero.
Two separate systems would drift apart, and the demo would prove nothing about the big one.

## What we chose

```mermaid
flowchart LR
    U[Users] --> E["CloudFront (web firewall in the ideal design)"]
    E --> L["Lambda: one copy per running answer"]
    L --> C{Shared question already answered?}
    C -- yes --> A[Checked answer]
    C -- no --> M["Main model, then backup model"]
    M --> A
    L --> S["DynamoDB: limits and history"]
```

- **Serverless everywhere.** More users start more copies. No users, almost no bill.
- **One setting,** `capacity`: `demo` or `full`. Same code, same security rules.
- **A backup model** answers when the main one is busy or down.
- **An answer cache** (Redis-compatible) for repeated questions about sales. A fingerprint of the data, the
  definitions, the code and the models is in the key. Private answers are never cached. Full size only.
- **One daily spend cap** for the public chat, the signed-in chat and the reports together.
- **Rows that every answer writes** are spread over eight database partitions, so no single one is full first.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Kubernetes (EKS) for the live product | About $205 a month before the first user; right when many teams share a platform (ADR-0008) |
| AgentCore Runtime for chat or long investigations | It bills memory between questions, so short chats cost more. Long investigations need saved steps anyway, which Step Functions gives. The demand agent gets a trial on dev |
| The web firewall in the live product now | About $8 a month with no visitors. It is in the ideal design, and goes on first for a company (owner's decision, 27 Dec 2026) |

## What it cannot do yet
- It has not been load tested. The sizes are worked out, not measured.
- `full` has never been applied. It needs quota increases, key rights in the bootstrap, and the cache server:
  its public endpoint needs a newer Terraform AWS provider than ours. The cache code is built and off.
- Each Lambda copy carries the sales data as a file. That suits many readers, not large or fast-changing data.
- One region. If Mumbai fails, the product is down. A sleeping standby in Tokyo is designed (the nearest region with
  every service and model used, checked 27 Dec 2026); it is not built.

## In short
> "It is designed for a million users: about 52 questions a second at peak. It is serverless, so idle costs
> almost nothing. One setting moves it from demo size to full size. A daily cap protects the bill."

## New words
| Word | Meaning |
|---|---|
| serverless | You pay per use; there is no machine to keep running |
| throttled | The service refuses a call because too many came at once |
| WAF | A web firewall: it blocks bad requests before they reach the app |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Sizing.** The traffic is assumed. The answer time is measured: 173 streamed answers on prod, 13 to 26 Dec 2026, averaged 4.35 s (half under 1.9 s, 95% under 17.2 s).

| Step | Number |
|---|---|
| Users | 1,000,000 |
| Active each day, 10% | 100,000 |
| Questions each, 5 | 500,000 a day |
| Average over 8 busy hours | 17.4 a second |
| Peak, 3 times the average | 52 a second |
| Answers running at once, at 4.35 s each | 226 |
| Model calls, 3 per question, no cache | about 9,400 a minute |

**The two sizes**

| Limit | `demo` (today) | `full` |
|---|---|---|
| Model dollars a day, everybody | 0.50 (prod 0.30, dev 0.20) | 300 (about 155 expected) |
| Streaming answers at once | 5 | 400 |
| API requests a second / burst | 2 / 5 | 100 / 200 |
| Signed-in questions a day, everybody | 500 | 1,000,000 |
| Web firewall | off (cost) | in the design, not in the code |
| Our own encryption key | off (cost) | on |
| Guardrail text units a second | 25 (its limit now) | 100 (a quota request; about 52 needed) |
| Lambda copies the account must allow | 400 (its limit now) | 1,000 (a quota request) |

**Limits read on 27 Dec 2026, Mumbai**

- Gemma 3 12B: 10,000 requests and 100 million tokens a minute. Peak use without a cache is about 94% of
  the requests, which is why the cache and the backup model are part of the design.
- DeepSeek V3.2: 10,000 requests and 100 million tokens a minute.
- One DynamoDB key takes 1,000 writes a second. The shared spend counter gets about two writes a question,
  so it holds to about 500 questions a second. Past that, split the counter.
- WAF: $5 a month per web ACL and $1 per rule, plus $0.60 per million requests. AWS changes this on
  1 February 2027 to about $7.30 a month per protected resource.
- CloudFront's free plan includes a firewall, but not custom response headers. We need those for the strict
  content security policy (`cdn.tf`), so we do not use that plan.

**Estimated bill at full size,** no cache: about $155 a day for the model (500,000 at $0.00031) and about $29
for Lambda (4.35 s at 1 GB, $0.0000133334 per GB-second). Guardrails add about $200 a day
($0.40 per 1,000 questions). The sales database adds about $90 a day (one query per question, an assumption, at $0.00018
measured), Neptune about $13 (smallest size, all day), DynamoDB about $5 and logs about $4.50 (9.5 write units and 13 KB
per answer, measured on prod over 272 answers), S3 Vectors about $2.70. That is about $15,000 a month, or about
1.5 US cents per user, when the company uses its own login. With 40% cache hits: about $9,700.
Company users through Cognito would add up to $15,000.

**What would change this decision:** steady traffic all day, where containers become cheaper than Lambda;
answers that run for many minutes; or a client that needs a second region.

</details>
