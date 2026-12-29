# 27. When may a fine-tuned model write report sections?

**In one line:** We train a small model on the text our reviewers approved, and it replaces the prompt only if it beats the best prompt by a fixed margin, on months it never saw.

## The problem
Reviewers change some drafts before they publish them. What they cut and how they word a forecast is known only from our own gate.
A better prompt might teach the model the same thing for free.
If we train without a fair test, we cannot tell which one helped.

## What we chose

```mermaid
flowchart LR
    A[Reviewer approves or edits at the gate] --> B[Record per section: draft, published text, reason]
    B --> C[Data builder: re-check, grade, split by month]
    C --> D[Arms on test months: B0, B1, B2, B3, FT]
    D --> E{Gate: G1 data, G2 headroom, G3 promotion}
    E -- all G3 pass --> F[Ship the tuned model]
    E -- any G3 fails --> G[Ship B2, the best prompt]
```

- **Capture:** each decision a person makes saves every section: the draft, the published text, edited yes or no, and a reason code.
- **Grades:** gold = a person edited it; silver = approved unchanged; bronze = passed every check, but no person saw it.
- **Every target is checked again** by the number checker and the skill rules. A target that fails is dropped and counted.
- **Split by time:** train on report months up to Mar 2013; test on Apr to Nov 2013. Never a random split.
- **The gate decides.** The thresholds below were fixed before any training.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Train because it is cheaper | A report costs under one cent. Cost is not a reason. |
| Random train/test split | May's trend shows April. A random split leaks neighbouring months. |
| Count bronze as reviewed | No person read it. It can only top up training, never prove the gate. |
| Compare FT only with the plain prompt (B0) | A few good examples in the prompt (B2) may do as well. FT must beat B2. |
| Fine-tune in Mumbai | Nova Micro can be tuned only in US East (N. Virginia). Public sample data, so that is fine. |

## What it cannot do yet
- The web page has no editor. Edits go through the command line, or as JSON in the decision request.
- The web gate always reports the newest month. Past months are replayed from the command line with a copy of the data "as of" that month.
- One proof run so far (6 Dec 2026, on machine-checked drafts, no person's review): the tuned model was not promoted. The real result needs 100 reviewed sections.

## Try it
```
pytest -q tests/agents/report/test_finetune_capture.py tests/finetuning/test_train_job.py     # offline, fakes only
```
What was measured is in [the evidence page](../evidence/fine_tuning_section_writer.md).

## In short
> The use case is a section writer trained on what our reviewers approved at the publish gate. Every target is re-checked by the number checker, so it is code-verified as well as human-approved. I split by month, because a random split leaks. I compare the tuned model with a prompt ladder: the plain prompt, written style rules, and three approved examples. It ships only if it beats the best prompt by 20% on edit distance and keeps every guardrail. Cost was never the reason: a report costs under a cent.

## New words
| Word | Meaning |
|---|---|
| fine-tuning | Training a model a little more on our own examples |
| arm | One way of writing the sections, measured on the same test |
| edit distance | How many words you must change to turn one text into another |
| gold / silver / bronze | Edited by a person / approved as is / checked by code only |
| time split | Train on earlier months, test on later months |
| headroom | How much better the best prompt could still get |
| first-pass rate | Share of drafts the checks accept with no repair |
| as-of copy | A copy of the data that stops at the end of a past month |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05. Built and tested offline. Retired on 9 Dec 2026.
The section writer (`finetuning/section_writer/`): The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.
What stays: the capture at the gate (`agentic_reporting/agents/report/reviews.py`) and the training request (`finetuning/train_job.py`).
The commands that listed and exported those reviews were removed on 29 Dec 2026; the last commit that held them is d6859a0.
**2026-12-06, proof run on bronze (no person reviewed yet, so G1 fails and this is not the real result):**
Nova Micro tuned on 96 bronze sections in us-east-1 (48 min, loss 0.183 to 0.125, about $0.18).
On the 51 test sections, tuned vs untuned Nova Micro: first-pass 82% vs 49%, unverified numbers
3 vs 61, distance 0.57 vs 0.71. Against the gate: distance 0.57 vs B2's 0.42 (FAIL), first-pass
82% vs B0's 35% (PASS), golden 2 unverified (FAIL), $0.00008 vs B3's $0.0015 per passing
section (PASS). **Decision: ship B2.** Model, deployment, bucket and role deleted the same day.
The real run follows the review replay.
The numbers are in [the evidence page](../evidence/fine_tuning_section_writer.md).

### What the gate records (`agentic_reporting/agents/report/reviews.py`)
One `gate_review` item per decided report (owner `org`, key = thread, written once like the
audit row). Per section: skill and version, section id, heading, instruction, word limit, the
facts table (columns, rows, facts, dates), forecast provenance, the draft (after the one
repair), whether the draft passed every check, the published text (after `[unverified]`
redaction), edited yes or no, reason code, reviewer, model, decision time, report month.
Rejected reports are recorded too (no published text). `--no-gate` runs are not reviews.

Reason codes: `wrong_fact` (since 29 Dec 2026), `wrong_emphasis`, `wording`, `hedging`, `too_long`,
`missing_point`. Their one home is `core/feedback_record.py`.

How an edit gets in: `approval.decide(..., edits={section: {text, reason}})`. It refuses (and
leaves the run paused) an edit with a number not in the section's facts, an unknown section, a
missing reason, or an edit on a rejection. The gate re-checks the edited text; the published
page redacts anything unsupported, as for a model draft. CLI: `--drafts-out FOLDER`, then
`--edit SECTION FILE REASON`. Web: `"edits"` in the decision body (4 KB body cap).

The report month is not an input. It is read back from the SQL rows (the latest `YYYY-MM`
or `Qn YYYY` in a non-forecast section).

### The data set (`finetuning/section_writer/dataset.py`)
| Drop reason | Why |
|---|---|
| report rejected, section not drafted | no approved text |
| published with `[unverified]`; fails the number checker; breaks a skill rule | the target must pass every check again |
| report month outside 2012-01 .. 2013-11 | outside the replay window |
| forecast trained after the report month | it would leak the future |
| bronze not used here | `--bronze off` (default), or a test month with `--bronze train` |
| contains a Nova reserved word; over 32k tokens | the job would fail |
| duplicate (same skill, section, month) | best grade wins, then the latest decision |

Training line = the B0 prompt (system + user, as the product sends it) and the target as the
drafting JSON `{"text", "numbers_used"}`; the checker works out the citations. Format:
`schemaVersion: bedrock-conversation-2024`, `system`, `messages` user then assistant
([AWS: Nova data preparation](https://docs.aws.amazon.com/nova/latest/userguide/fine-tune-prepare-data-understanding.html)).

### The arms (`finetuning/section_writer/evaluate.py`)
| Arm | Model | Prompt |
|---|---|---|
| B0 | `google.gemma-3-12b-it` (Mumbai) | the product's prompt |
| B1 | same | B0 + `style_rules.md` (rules from train-month edits; regenerated by the builder) |
| B2 | same | B1 + 3 approved sections of the same section, train split only, gold first |
| B3 | `deepseek.v3.2` (Mumbai) | the B1 prompt |
| FT | tuned `amazon.nova-micro-v1:0:128k` (us-east-1) | the B0 prompt, asked for plain JSON text as trained |

One call per section, no repair. "Approved unchanged" = word edit distance at most 0.10.

### The gate (`finetuning/section_writer/gate.py`, thresholds in `finetuning/section_writer/config.py`)
| Gate | Rule | If it fails |
|---|---|---|
| G1 data | at least 100 reviewed sections (gold + silver, after drops), at least 30 gold, train months end by 2013-03 and test months lie in 2013-04 .. 2013-11 | keep reviewing; do not train |
| G2 headroom | B2 leaves under 80% of test sections approved unchanged | train once for the record (about $3, estimate), expect no promotion |
| G3 promotion | FT mean edit distance at least 20% lower than B2's; FT first-pass rate not below B0's; zero unverified numbers on the golden reports with FT; FT cost per passing section not above B3's | do not promote; ship B2; write the result here |

Promote only if G1 and all four G3 rules pass. G2 is advice, not a block.

### Honest limits
- One reviewer, so "house style" is one person's style.
- Approved text is anchored on the draft it started from; a reviewer edits rather than rewrites.
- The job and the tuned model live in us-east-1 (not Mumbai). Fine for public sample data.
- Not justified by cost: a report costs under one cent (Gemma: about $0.0006 per report).

### Where section D and the code differ
- D3 says 8 sections per monthly report; the monthly skill has 7 (the quarterly has 5).
  The replay is 23 monthly and 7 quarterly reports: at most 196 sections, 166 without forecast sections.
- D3 says "a JSONL export to S3"; the export writes a local file (`agentic_reporting.agents.report.reviews export`), copied to S3 by hand.
- Left out: the online check after promotion, the QLoRA arm, rules written by a model, serving FT inside the product.

</details>
