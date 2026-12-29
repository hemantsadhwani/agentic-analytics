# 56. Where does feedback go?

**Status:** Decided and built 29 Dec 2026. On dev and live on prod since 29 Dec 2026. An approver's edit was given on real cases on both, and a ticket's outcome on dev ([dev](../runbooks/first_deploy_of_the_tower.md#record), [prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)). The nightly file's export has not been seen to run. Code: `agentic_reporting/core/feedback.py` and `feedback_export.py`.

**In one line:** Every signal, from a person or from code, becomes the same small record, and one file a night holds them all.

## The problem
The product already hears a lot. Approvers edit reports, people correct the chat, and code refuses wrong numbers.
Each of these is kept in another place and in another shape, or only in a log.
So nobody can ask: which agent fails most, for which reason, and since which prompt?

## What we chose

```mermaid
flowchart LR
    A[Approver: yes, no, edit] --> R[(One feedback record)]
    V[Reader: thumbs, dismiss, correction] --> R
    C[Code: check failed, repair, refusal, limit] --> R
    T[Closed ticket: outcome] --> R
    R -->|every night| F[One file in S3]
    F --> I[Improvement team]
    R --> Q[Quality page]
```

- **One shape for twelve signals.** Each names the thing it is about, the agent, the prompt's hash, the model and the release.
- **Reasons are codes from a fixed list.** An unknown code is refused, so counting always works.
- **No free text.** No field takes a sentence, so nothing a visitor typed can be stored here.
- **A plain file is the hand-over.** The improvement team reads the file and needs no right on the live table.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A table for each signal | Every question about quality would join them all again |
| A comment box | It collects names, secrets and planted orders, and it cannot be counted |
| Read it out of the logs | Logs are for faults. They expire, and their shape changes with the code |
| A feedback product from outside | One more place that holds users' data, for a dozen fields |

## What it cannot do yet
- A thumb down does not say why. The trace has to show it.
- Few people use the product, so counts will be small. No trend may be read into them.
- A record that cannot be saved is lost, with a line in the log. The answer goes out anyway.
- Some repairs are not visible from outside the chat, so they are not counted: its own prose, and answers from documents.

## Try it
```
python -m pytest tests/core/test_feedback.py tests/api/test_feedback_flow.py
python -m agentic_reporting.core.feedback_export --day 2026-12-28    # needs the state table and the bucket
```

## In short
> Every signal has the same small shape: what it is about, which agent, which prompt, which release, and a reason from a list. There is no free text, so it is safe to keep and easy to count. A nightly file hands it to the team that turns failures into tests.

## New words
| Word | Meaning |
|---|---|
| signal | One thing that somebody, or some code, said about a result |
| hash | A short fingerprint of a text; another text gives another hash |
| JSON lines | A file with one record on each line |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

```
{"id":"f-…","at":"…","signal":"edit","reason":"wrong_emphasis",
 "subject":{"kind":"case","id":"C-…"},"agent":"action","trace_id":"…",
 "release":"release-abc1234","prompt":{"name":"ticket","hash":"9f2c…"},"model":"…","by":"u:…"}
```

| Signal | Reasons |
|---|---|
| `approve`, `thumb_up`, `thumb_down`, `correction` | none |
| `edit` | `wrong_fact` (the text says something untrue; since 29 Dec 2026), `wrong_emphasis`, `wording`, `hedging`, `too_long`, `missing_point`; required |
| `reject` | the same codes; may be left out |
| `dismiss` | `not_a_real_change`; it is about the watcher, which is code, so `agent` is empty |
| `check_failed`, `repair_used` | in a text: `wrong_number`, `wrong_period`, `no_source`, `cause_word`, `too_long`, `wrong_format`; in a query: `wrong_query`; may be left out |
| `refused` | `unsafe_text`, `not_allowed`, `not_understood`, `no_data`; may be left out |
| `limit_hit` | `calls`, `usd`, `deadline`, `daily_cap`; may be left out |
| `outcome` | `cause_confirmed`, `not_the_cause`, `no_action_needed`; required |

- **A thumb needs something of one's own.** A visitor may rate an answer or a case that belongs to their session or account. A second thumb from the same person replaces the first. All visitors together may give 500 thumbs a day.
- `by` is a user id (`u:…`), a part of the product (`system:…`) or `visitor`. It is never a name.
- The file is `feedback/YYYY-MM-DD.jsonl` in S3, by UTC day. A small function writes it at 00:20 UTC. It may only read feedback and write under `feedback/`. Records and files expire after 90 days.
- A thumb that a person changes after midnight can stand in two files.
- Report edits stay where they are (`reviews.py`), with their text. The feedback record says only that there was one, and why.
- The Operations rows (`ops.py`) now name the release. For each trace they also keep the agent, the prompt and the model, so a thumb can name them later.

</details>
