# 56. Where does feedback go?

**Status:** Decided 29 Dec 2026, not built yet. Only the record exists (`agentic_reporting/core/feedback_record.py`); nothing writes one.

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
- **Nothing writes a record yet.**
- A thumb down does not say why. The trace has to show it.
- Few people use the product, so counts will be small. No trend may be read into them.

## Try it
```
python -m pytest tests/core/test_feedback_record.py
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
| `edit` | one of the five codes of `approval.py`; required |
| `reject` | the same codes; may be left out |
| `dismiss` | `not_a_real_change`; it is about the watcher, which is code, so `agent` is empty |
| `check_failed`, `repair_used` | `wrong_number`, `cause_word`, `too_long`, `wrong_format`; may be left out |
| `refused` | `unsafe_text`, `not_allowed`, `not_understood`, `no_data`; may be left out |
| `limit_hit` | `calls`, `usd`, `deadline`, `daily_cap`; may be left out |
| `outcome` | `cause_confirmed`, `not_the_cause`, `no_action_needed`; required |

- `by` is a user id (`u:…`), a part of the product (`system:…`) or `visitor`. It is never a name.
- The file is `feedback/YYYY-MM-DD.jsonl` in S3.
- Report edits stay where they are (`reviews.py`), with their text. The feedback record says only that there was one, and why.
- The Operations rows (`ops.py`) know the route and the status of an answer. They do not know the agent or the prompt yet.

</details>
