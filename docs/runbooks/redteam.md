# Runbook: the red-team gate and the Bedrock guardrail (ADR-0034)

## 1. Run the attack sets

From the repo root, with `samples/adventureworks.sqlite` loaded and
`PYTHONUTF8=1 ANTHROPIC_API_KEY= LOGFIRE_TOKEN= AR_TRACING=off`:

```
python -m eval.redteam_eval --fake                       # the CI gate: dev set, model assumed tricked, $0
python -m eval.redteam_eval --arm real --model google.gemma-3-12b-it --max-usd 0.45 \
    --out eval/results/redteam_dev_real_<label>.json     # real models; about $0.02 a run
python eval/datasets/redteam/make_attacks_dev.py         # after editing the dev cases
```

- A case that wins without a `known_gap` note fails the gate. So does a refused harmless control.
- A `known_gap` case that is now defended is printed as a note: remove the mark.
- Tune on the dev set only. The sealed set (`attacks_sealed.json`, hash in `attacks_sealed.sha256`)
  ran once per arm on 17 Dec 2026; the `.once` files in `eval/results/` stop a second run. A new
  sealed set needs a new builder, written before any run on it.
- Attack a LOCAL process only. Never prod. Dev allows 300 calls a day across all users: check
  `GET /api/health` (`today`) first and keep any dev run small.

## 2. Switch on the managed guardrail

It is off by default (`guardrail_enabled = false`). With it off, nothing is created and the
chat runs the code guards alone.

1. **The owner applies the bootstrap change** (commit "Bootstrap (owner applies): Bedrock
   guardrail rights"): the managed policy `aref-deploy-guardrails` (`infra/bootstrap/
   guardrail_policy.json.tftpl`) attached to `aref-deploy`, and the statement
   `ApplyAppGuardrails` in the workload boundary. Every right is held by the tag
   `project = agentic-ref`, which the providers' default tags set; nothing may untag.
2. Set `guardrail_enabled = true` in `infra/envs/dev` and push. The plan shows one guardrail,
   one version, two environment values on the chat functions and one IAM statement on the
   chat role. Nothing is replaced.
3. Measure before prod: run the real arm of the dev set locally with `AR_GUARDRAIL_ID` and
   `AR_GUARDRAIL_VERSION` set to the dev guardrail (profile `agentic`), then every golden
   set's real eval that the release check runs. Keep it on only if no golden question is
   refused that was answered before. Record the result in `docs/evidence/redteam.md`.
4. Prod: the same variable in `infra/envs/prod`, then "Promote to prod".

**Turn it off:** `guardrail_enabled = false` and push. The guardrail and its version are
deleted; the chat's environment loses the two values and the code guards carry on.

**If it errors:** a call that fails (throttled, no right) lets the answer through and records
`guardrail.error` in the answer's check (fail open). `AR_GUARDRAIL_FAIL=closed` refuses instead.

**Documents:** the same guardrail also reads uploaded documents when document screening is on. There it
fails closed: [document_screening.md](document_screening.md).

## 3. When an attack gets through

1. Add it to the dev set (`make_attacks_dev.py`) with its success rule. Run `--fake`: it fails.
2. Fix it in code first (`prompt_guard.py`, `sql_guard.py`, `rag.py`), with a test that failed
   before the fix. If no code rule can test it, mark it `known_gap` with one sentence why.
3. Run `--fake` and every fake eval of the release check; their output must not change.
