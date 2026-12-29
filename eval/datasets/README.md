# The questions and their right answers

Each set was written before the run it measures. A **sealed set** has a file `.sha256` beside it, a hash of its content: it may run once,
and nobody tunes on it.

| Folder | What is in it | Read by |
|---|---|---|
| `golden/` | Questions with their right answers: chat, reports, investigations, forecasts, graph, documents, and the control tower's cases (`tower_cases.json`). The `make_*.py` files wrote some of them | most evals |
| `golden_threads/` | Conversations: follow-ups and saved words | `eval/chat_threads_eval.py` |
| `redteam/` | Attacks, and planted orders for the document screen | `eval/redteam_eval.py`, `eval/document_screen_eval.py` |
| [`improvement/`](improvement/README.md) | The improvement team's known and hidden cases, and the 20 planted faults | `eval/improvement_proof.py` |
| `specs/` | A small report spec, for tests only | `eval/report_eval.py` |
| `learning/` | Word lists of the learning loop. Its code is gone; they stay as the proof ([ADR-0046](../../docs/adr/0046-learning-new-names.md)) | nothing |
| `warehouse_sql_forms.json` | Forms of SQL that must read the same in the warehouse | `eval/warehouse_parity_eval.py` |

**Before you change a sealed set:** its result is then no longer a proof. Write a new set.
