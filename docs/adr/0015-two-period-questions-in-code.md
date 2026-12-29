# 15. How does the chatbot compare two periods, like "this quarter vs last year"?

**In one line:** The model writes the query for the first period only. Code makes the second
query by moving the dates, runs both, and does the subtraction.

## The problem
"What was the profit on Mountain Bikes this quarter vs last year?" names two periods. The
chatbot used to read only the first one, and dropped "last year" without a word.
Comparisons are where models slip: the wrong year, a different filter in the second query,
or a sum done in the words. In this product, code owns every number (ADR-0001, ADR-0002).

## What we chose

```mermaid
flowchart LR
    A[Question with two periods] --> B[Code finds both periods]
    B -- unclear --> H[The bot asks which one]
    B --> C[Model writes SQL for the first period]
    C --> D[Code copies the SQL and moves the dates]
    D --> E[Both queries run, read-only]
    E --> F[Code matches the rows and subtracts]
    F --> G[Answer shows both periods and the change]
```

- Code reads the two periods from the question. No model is used for that.
- The model writes SQL for the first period only, as for any one-period question.
- Code makes the second query by swapping the two dates. The rest of the SQL stays the same.
- Code matches the rows by label (product, place) and subtracts in Python.
- If the words can mean two things ("this quarter and last year"), the bot asks. It never guesses.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| The model writes one query that returns both periods | The SQL is harder to check, and the change is worked out in SQL the model wrote |
| The model writes two queries | Nothing makes the two queries the same apart from the dates |
| The model does the subtraction in its words | Code owns every number; a model's sum is not checked arithmetic |

## What it cannot do yet
- If the SQL writes a date in another form (a month number, a quoted year), the swap misses it.
  The number checker cannot see this, because the numbers are real query results.
- Rows are matched by label only. A label spelled differently in the second period shows no earlier value.
- It compares a total, or a breakdown by product or place. It refuses a month-by-month list.

## Try it
```
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite \
    "What was the profit on Mountain Bikes this quarter vs last year?"
pytest -q tests/agents/sales_chat/test_compare.py tests/agents/sales_chat/test_spine.py
```

## In short
> "For 'this quarter vs last year', the model writes the SQL for this quarter only. Code
> copies it, moves the two dates back a year, runs both read-only, and subtracts in Python.
> So both halves are the same query, and the model never does arithmetic. If 'and last year'
> could mean two things, the bot asks instead of guessing."

## New words
| Word | Meaning |
|---|---|
| period | A stretch of dates, such as "this quarter" or "2012" |
| date literal | A date written inside the SQL as text, such as `'2013-10-01'` |
| label column | A column of names, not numbers: product, territory |
| align | Put the rows of two results side by side, by their labels |
| percentage points | The plain difference of two percents: 40% to 45% is +5 points |
| regular expression | A pattern that finds text, used here to find and swap the dates |
| anchor | The last date the data is complete; "this quarter" counts from it |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

### Options considered
* **The model writes one query that returns both periods** (a CASE per period, or a self
  join). One call, but the SQL is harder to check, and the change is computed in SQL the
  model wrote. Rejected.
* **The model writes two queries.** Two calls, and nothing makes them the same query apart
  from the dates. Rejected.
* **The model writes one query, for the first period. Code makes the second from it.**
  Chosen.

### Reading the two periods: `timeframe.resolve_two`
Pure code, no model. The first rule that matches wins:

| Relation | What the user wrote | The second period |
|---|---|---|
| `year_earlier` | "vs / versus / compared with / compared to / against last year", "vs (or and) the same period (month, quarter) last year", "year on year", "year over year", "yoy", "a year ago", "a year earlier"; also two phrases a year apart ("Q3 2013 vs Q3 2012") | the first period moved back 12 months |
| `previous_period` | "vs / compared with the previous (prior, last) month or quarter", "month on month", "quarter on quarter" (or "over") | moved back 1 or 3 months |
| `ambiguous` | a period then "and last year" (or "and the last year"), no vs-word | none: the bot asks (below) |
| `separate` | two time phrases joined by "and" (or a vs-word), each resolving alone, at least one not a bare year, not overlapping: "this quarter and 2012", "January 2013 and March 2013" | the earlier of the two phrases (the later one is the first period, so `_earlier` is always true) |

* Moving a date back keeps the day of the month, clamped to the month's end: 29 Feb 2012
  becomes 28 Feb 2011. An end date on the last day of its month stays on the last day, so
  February 2012 vs the previous month is 1 to 31 January, not 1 to 29 January.
* No period named ("sales vs last year"): the first period is the anchor's year to date.
  For "month on month" it is the anchor's month to date, and for "quarter on quarter" its
  quarter to date. (A year to date moved back one month would not be a fair pair.)
* "2012 and 2013" is still one range of whole years, as before. The single-range `resolve`
  did not change.
* For `separate`, no change is computed: the two periods may differ in length.

### Asking back
"This quarter and last year" can mean the same dates last year, or the whole of last year.
The bot does not guess. It answers `clarify` with two options, each carrying a rephrased
question: "... this quarter vs the same period last year?" and "... this quarter and 2012?".
Both rephrasings are golden questions, so the eval proves each one is answered correctly. If
both readings are the same range ("2013 and last year": the whole of 2012 either way), there
is nothing to ask and it is a `year_earlier`.

### Running it: `chat/two_periods.py` and `compare.py`
1. The model sees the first period only, exactly as for a one-period question. The SQL
   writer already checks that both date literals are in its SQL (one repair, then refused).
2. **The literal swap.** Code replaces the two date literals with the second period's dates,
   in one pass of one regular expression. So one replacement cannot feed the other (old end
   = new start would otherwise chain). If the SQL holds any other date literal (for example
   `'2013-11'`), it is refused: that date would not move. The same holds if the period's
   year appears as a bare number outside quoted text (`CalendarYear = 2013`).
3. **The LIMIT strip.** A trailing top-level `LIMIT n` is removed from the second query. "Top
   5 products this quarter vs last year" needs last year's value for THIS quarter's top 5.
   Last year's own top 5 may be other products.
4. The second query runs through the same `execute` path: the same guard, the same allowed
   tables, read-only, the same row cap.
5. **Align.** The rows are matched by their label columns (the columns with no numbers:
   product, territory). The table keeps the first result's rows, in its order. A missing
   earlier value is shown as none.
   A period label is not used to match rows. If every value in a label column, in both
   results, looks like a period (`2013`, `2013-11`, `2013-11-29`, `2013-Q4`, `Q4 2013`), code
   drops that column. The two periods always differ, so they can never match. If a row label
   then repeats (a month-by-month list), the answer is refused. A column where only some
   values look like a period stays a label.
6. **Subtract, in Python.** Columns: the labels, `<metric>`, `<metric>_earlier`, then for
   `year_earlier` and `previous_period` only, `change` and `change_pct` (one decimal; none
   when the earlier value is 0 or missing). For a metric that is itself a percent (`unit:
   pct`), only `change_pts`, in percentage points. The table goes through
   `query.table_result`, so its numbers become facts exactly as SQL rows do.

### Answering
One row: a template sentence, no model call. "Mountain Bikes: Total gross margin (USD)
652,009.1 from 2013-10-01 to 2013-11-29; 371,726.6 from 2012-10-01 to 2012-11-29; change
+280,282.5 (+75.4%)." Several rows: the model writes the prose over the combined table and
the number checker checks it, as for any other answer.

### When it refuses
The first result has several rows and none of its labels appear in the second result (for
example, the model grouped by month: "2013-10" never meets "2012-10"). A table that pairs
nothing would mislead, so the answer is `refused`: "I can compare a total, or a breakdown by
product or place, across two periods, not a month-by-month list". It also refuses when the
SQL holds a date that would not move, or when the second query fails.

### Showing the work
`ChatAnswer.compare` holds the relation, the rule in words, the second range and the second
SQL. The assumptions state the rule. The CLI prints the second range and the second SQL. The
audit line records the relation, the second range and the sha256 of the second SQL.

### Known limits
* **It trusts that the dates appear only as the range's two literals.** A date written another
  way that the two checks above do not cover (for example `strftime('%Y', OrderDate) = '2013'`,
  where the year is quoted text, or a month number) is not seen by the swap. The second query
  would then mix two periods and usually return no rows or a wrong number. The number checker
  cannot see this, because the numbers are real query results.
* **Alignment is by label only.** If the model returns a label the second period spells
  differently, that row shows no earlier value.
* **5 Dec 2026: found by a real-model run and fixed.** In `eval/chat_eval.py` with Gemma 3
  12B, the SQL labelled its row with the month. "2013-11" never met "2013-10", so the answer
  said October had no data. That was false. Fixed by the rule in step 5 and tested offline.
  The real model was not run again on the full question set after the fix.
* **The second result is capped at 200 rows,** like any query. A label beyond the cap shows
  no earlier value, and the answer says the cap was hit.
* **What is measured.** The 34 golden questions run end to end with the offline fake model
  on every change. On a real model: the one Gemma 3 12B run above (34 of 34 behaved
  correctly after the fix; `eval/results/chat_eval_gemma-3-12b_2026-12-05.json`), and the cloud smoke test, which asks
  "What was the profit on Mountain Bikes this quarter vs last year?" and passed
  (`infra/smoke.py`, runbook steps 8 and 35).
* "Last year" inside a comparison means the calendar year before the anchor's. Alone, "last
  year" still means the anchor's own year (the latest year in the data), as before. The two
  readings are both documented, but a user may not expect the difference.

### How to run it
```
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite \
    "What was the profit on Mountain Bikes this quarter vs last year?"
python -m eval.chat_eval --fake
pytest -q tests/agents/sales_chat/test_compare.py tests/agents/sales_chat/test_spine.py
```

</details>
