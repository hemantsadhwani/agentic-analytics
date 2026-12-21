# Plan: apply the house standard to this repo

**Size:** risky (changes CI and runtime code in a public repo; `main` deploys dev)
**Date:** 2026-12-21
**Decided by the owner, 21 Dec 2026:** fix every finding now (no lint baseline); CI reads the code
map script from the public golden-rules repo at a pinned commit; a redeploy of dev is accepted;
commit and push once the local checks pass.

## Goal
The house lint rules and the code map run in CI on every push, and the whole tree passes them.
Behaviour does not change: every refactor keeps what the code does.

## Assumptions
- The house rules are golden-rules, skill `python-style`, file `ruff-rules.toml`.
- With the house rules and this repo's settings, the tree had 708 findings in 156 files
  (ruff 0.17.4, 21 Dec 2026). 395 were `print` in command-line scripts, which the house rule
  allows; they are exempted by folder or file in `ruff.toml`. 313 are real fixes.
- The code map size limits (function 50 lines, module 400 lines) start from a baseline taken
  after the refactor: they may shrink, never grow. Splitting 42 large modules is not this plan.

## Changes
| File | What changes |
|---|---|
| `ruff.toml` (new) | The house rules, plus this repo's settings and the command-line exemptions |
| `pyproject.toml` | The old `[tool.ruff]` block is removed, so one config remains |
| 117 Python files | The 313 findings fixed, in six batches below |
| `docs/CODEMAP.md`, `docs/codemap.baseline.json` (new, generated) | The map and the accepted sizes |
| `.github/workflows/ci.yml` | Job `lint`: ruff 0.17.6; the code map check; fails if the committed map is stale |
| `Makefile` | `make lint` runs the same checks as CI |
| `docs/adr/0039-one-house-standard.md` (new) | The decision page |
| `CLAUDE.md` | The "Ruff clean" rule becomes the house standard rule |

## Reuse
golden-rules `ruff-rules.toml` and `code_map.py` (commit 4217318).

## Steps
Each batch: fix its files, then `ruff check` on them and the full offline test suite. One local commit per batch.

1. **Small fixes:** naming (N8xx), simplifications (SIM), `except Exception` reasons, the one library `print`. 75 findings.
2. **Chat core:** chat, schema_graph, sql_guard, sql_compile, timeframe, values, followup, forecast_chat,
   reader, graph_chat, text_to_cypher, check, period_check, compare, rag, retrieval, doc_index.
3. **Rest of the package:** blocks, session, ask, run, draft, graph, approval, memory, preferences, metrics,
   tracing, trace_view, trace_export, remote_index, ontology, graphdb, render_html, progress, providers.
4. **Service, stores, A2A caller:** service, web_api, demo_api, store/*, demand_review/*.
5. **Ingestion and investigations:** ingest/*, investigate/*.
6. **Everything outside the package:** forecasting, demand_agent, finetuning, infra, samples, eval.
7. Config, map, CI, Makefile, decision page, CLAUDE.md. **Check:** `make lint` exits 0.
8. Push. **Check:** CI green on GitHub, then the dev deploy and its smoke test pass, then every chip
   clicked on dev (release-check skill).

## Proof
`ruff check .`, the code map check and the full offline suite pass locally; CI is green;
dev answers every chip as before.

## Out of scope
- Prod. It changes only through "Promote to prod", with the owner's approval, after the dev check.
- Splitting the 42 modules over 400 lines; the shared library; yantra; the study repo.
- `contracts.py` (frozen, version 1) and the two-agent boundary keep their rules.

## Rollback
`git revert` the batch commits and push; dev redeploys the previous code. Prod is untouched.

---

## Record (filled in at the end)
- **What changed:** the house lint rules and the code map now run in CI (`ruff.toml`, job `lint`, `make lint`).
  All 313 findings were fixed in seven batches (489147e to 53dcb4c), each proved against the old code:
  the full suite, the offline evals and byte-for-byte snapshots (API schema, ontology, reports, charts,
  telemetry names, A2A requests, store SQL, ingestion stores, generated datasets). `service.create_app`
  went from 404 lines to about 30; its routes now live in `agentic_reporting/routes/`. Functions over
  50 lines: 85 -> 35. Modules over 400 lines: 42 -> 47 (helpers added lines); all are in the baseline.
- **Why:** the code had grown hard to read, and nothing stopped it growing harder.
- **Proof:** `ruff check .` -> "All checks passed!"; code map `--check` -> exit 0; full offline suite at
  53dcb4c -> 3201 passed, 81 skipped (3200 at the start, plus one new test in batch 1). Not run here:
  graph-server tests and `cypher_eval` (CI runs them with Neo4j), the demand agent's forked re-test
  (skips on Windows; CI runs it on Linux), real-model and cloud paths (refactored by reading only).
- **Behaviour notes:** the model router's fallback note goes through `logging` (same one line on
  stderr); two benchmark scripts log a traceback when a real run fails; ingestion makes the enlarged
  picture copy only for captions that state a number (outputs identical).
