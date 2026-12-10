# Evidence: serving the question reader's base model on vLLM (10 Dec 2026)

Plan phase 8 of ADR-0032. Two runs on the same stack: the **base** model before tuning (first half
of this page), then the **tuned adapters** served as LoRA, scored on the dev questions and
benchmarked (section "The tuned reader", below).

## What ran

| Item | Value |
|---|---|
| Box | one EC2 `g5.xlarge` (1 x NVIDIA A10G 24 GB, driver 595.112.13), ap-south-1, on demand $1.208/h |
| Stack | `infra/finetune_evidence/` (Terraform, local state): own VPC 10.41/16, **no inbound rule**, SSM role, writes one S3 prefix; `shutdown -h +300` hard stop, power-off = terminate |
| Model | `Qwen/Qwen3-4B-Instruct-2507` (Apache-2.0), pinned commit `cdbee75f17c01a7cc42f958dc650907174af0554` |
| Server | vLLM 0.35.0, OpenAI-compatible, `--max-model-len 8192 --max-num-seqs 64 --gpu-memory-utilization 0.90` |
| 4-bit | llm-compressor W4A16, round-to-nearest, group 128, no calibration data, `lm_head` kept 16-bit (`quantise_w4a16.py`); served with vLLM's Marlin kernels |
| Prompt | the reader's full prompt: whole ontology in the system message (4,603 chars, **1,019 input tokens** measured) + one question; 49 questions cycled (`bench_prompts.json`) |
| Client | `finetuning/reader/bench.py` on the same box (no network in the numbers): streaming, temperature 0, max 256 tokens; per cell max(48, 4 x concurrency) requests after 4 warm-up requests |
| Matrix | {bf16, w4a16} x prefix cache {on, off} x JSON-schema-guided output {off, on} x concurrency {1, 2, 4, 8, 16, 32, 64} = 56 cells, **0 errors** |
| Run | S3 `evidence/vllm/base-2026-12-10/`; 39 minutes from start to all-done; raw cells in `eval/results/vllm_bench_base_2026-12-10.json` |

## The numbers that matter

Cache on, JSON-guided (how the reader would be served):

| Serving | Concurrency | First token p50 | Latency p50 / p95 / p99 | Time per output token p50 | Requests/s | $ per 1,000 requests |
|---|---|---|---|---|---|---|
| bf16 | 1 | 45 ms | 1,256 / 2,146 / 2,439 ms | 19.2 ms | 0.99 | 0.339 |
| bf16 | 16 | 100 ms | 1,668 / 3,122 / 3,252 ms | 25.4 ms | 9.06 | 0.037 |
| bf16 | 64 | 238 ms | 3,363 / 6,164 / 7,570 ms | 55.3 ms | 18.08 | 0.019 |
| w4a16 | 1 | 26 ms | 203 / 494 / 634 ms | 7.4 ms | 3.90 | 0.086 |
| w4a16 | 16 | 105 ms | 439 / 1,006 / 1,289 ms | 12.6 ms | 25.96 | 0.013 |
| w4a16 | 64 | 274 ms | 1,494 / 3,589 / 4,014 ms | 44.4 ms | 33.47 | 0.010 |

What each lever did, measured on the same questions:

1. **Prefix caching** (every request shares the 1,019-token system prompt). bf16, guided, 64 at once:
   4.90 → **18.08 requests/s** (3.7x), latency p50 12.8 s → 3.4 s. Single stream, first token
   160 ms → **45 ms**. Without it, the prompt is re-read for every request and the box saturates near
   5 requests/s.
2. **4-bit weights (W4A16).** Decode is memory-bound: time per output token, single stream,
   19.2 ms → **7.4 ms** (2.6x). With caching and guidance, 64 at once: 18.08 → **33.47 requests/s**,
   p95 6.2 s → 3.6 s. Caveat below: the 4-bit replies are shorter, so their quality must be scored
   before 4-bit is served.
3. **JSON-schema-guided decoding.** Every reply takes the schema's shape and enum values; replies
   are shorter (bf16: 91 → 53 output tokens), so requests/s rises (bf16, cache on, 64 at once:
   12.41 → 18.08). Unguided replies also parsed as JSON 100% of the time, but not to the schema:
   the sample reply used `"status": "success"` and `"metric": "internet_sales"`, neither of which
   exists. That gap (valid JSON, wrong meaning) is what the reader gates G0-G3 measure.
4. **Load.** Latency stays flat up to about 8 at once and bends after 16: bf16 guided p50
   1.26 s (1) → 1.47 s (8) → 1.67 s (16) → 3.36 s (64).

## Box or per-token API: the break-even

Nova Micro on demand (us-east-1, $0.035 / $0.14 per 1M input / output tokens, AWS pricing API read
10 Dec 2026; custom models cost the same) costs **$0.040-0.051 per 1,000 requests** at this prompt
size. The box costs $1.208/h whether it is busy or idle, so it is cheaper only above a **steady
6.6-8.4 requests/s** (about 24,000-30,000 requests every hour, around the clock). It can serve up
to 33 requests/s (4-bit, cached, guided).

Below that load, per-token serving wins and costs nothing when idle (the product's rule: deployed
things scale to zero). The box earns its place at sustained high volume, or when the prompt must
not leave the region (Nova custom deployments run in us-east-1; this box ran in Mumbai).

## Limits, stated up front

- **Base model, not tuned; speed only.** No reading accuracy is measured here: the arms scorer
  (`finetuning/reader/arms.py`) does that on the dev and sealed question sets.
- **4-bit replies differ.** W4A16 guided replies averaged 33 output tokens against bf16's 53 on the
  same questions, so the quantised model is writing something different. Its speed numbers stand;
  serving it needs its own accuracy score first. Round-to-nearest with no calibration is the
  simplest recipe; GPTQ or AWQ would keep more quality.
- One A10G, one run (not repeated), client on the same box, 48-256 requests per cell. The prompt
  here is the long one; the tuned reader is served with its 349-character training prompt, so its
  prefill is far smaller (measured in the adapter run).

## Teardown proof

Box launched 03:17:12 UTC, powered itself off after the run (`EXIT rc=0` 03:57:48; terminated
03:58:29), 41 minutes billed: **about $0.83** of EC2 (plus pennies of EBS and S3). Track cap was $8.

```
$ terraform destroy -var run_id=base-2026-12-10          # 2026-12-10T04:03:36Z
Destroy complete! Resources: 17 destroyed.

$ aws ec2 describe-instances --instance-ids i-03a7bb2df73d53f3c
terminated  2026-12-10T03:17:12+00:00  User initiated (2026-12-10 03:58:29 GMT)
$ aws ec2 describe-instances --filters Name=tag:env,Values=finetune-evidence \
    Name=instance-state-name,Values=pending,running,stopping,stopped
[]
$ aws ec2 describe-vpcs --filters Name=cidr,Values=10.41.0.0/16
[]
$ aws iam get-role --role-name aref-vllm-bench-box
NoSuchEntity
$ aws ec2 describe-volumes --volume-ids vol-01d198307dcf58c6a
InvalidVolume.NotFound
$ aws ec2 describe-security-group-rules --security-group-rule-ids sgr-089523b422409e73d sgr-0a268c575f93bb9e3
InvalidSecurityGroupRuleId.NotFound
```

`resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=agentic Key=env,Values=finetune-evidence`
still listed the terminated instance, its volume and two rules a few minutes after the destroy; the
tag index lags deletions, and each one was checked directly above (gone). Results and logs stay in
S3 under `evidence/vllm/base-2026-12-10/` (the inputs prefix was removed by the destroy).


# The tuned reader: three LoRA adapters on one server (10 Dec 2026, run `adapter-2026-12-10`)

Same stack, `-var adapters=reader-pilot=...,reader-full=...,reader-rw=...`. One vLLM 0.35.0 server
holds the bf16 base and all three QLoRA adapters (r 16, alpha 32, all 7 attention and MLP
projections; `--enable-lora --max-loras 3`), so one GPU serves every tuned model by name.

## Reading accuracy on the 60 dev questions (scored on the box)

`finetuning/reader/arms.py`, shipped in `reader_bundle.tgz` (code, training examples, dev questions
only; the sealed set never went to the box). Temperature 0, one call at a time.
File: `eval/results/reader_qlora_dev_2026-12-10.json` (every reply, outcome and latency).

| Arm | Prompt | Exact | Wrong | Invalid | Correct refusals | Latency p50 / p95 | Input tokens |
|---|---|---|---|---|---|---|---|
| qwen_few: untuned Qwen3-4B | whole ontology + 8 examples | 60.0% | 31.7% | 8.3% | 67% | 958 / 1,430 ms | 1,883 |
| qlora_pilot: tuned, pilot data | short instruction | 81.7% | 16.7% | 1.7% | 67% | 1,259 / 1,676 ms | 97 |
| qlora_full: tuned, full data | short instruction | 90.0% | 10.0% | 0% | 75% | 1,259 / 1,652 ms | 97 |
| qlora_rw: tuned, reworded data | `READER_PROMPT` (instruction + every governed name) | 90.0% | 10.0% | 0% | 75% | 1,288 / 1,683 ms | 325 |

Tuning took the same 4B model from 60% to 90% exact and cut wrong readings from 32% to 10%, with
about a sixth of the input. Single-call latency did not fall: at one call at a time decode
dominates, and LoRA decode is slower than the plain base (next section).

## Serving `reader-rw` (the prod-shaped adapter) with its 325-token prompt

Raw cells: `eval/results/vllm_bench_reader_rw_2026-12-10.json`. Cache on, JSON-guided:

| Concurrency | First token p50 | Latency p50 / p95 / p99 | Time per output token | Requests/s | $ per 1,000 |
|---|---|---|---|---|---|
| 1 | 54 ms | 1,408 / 1,661 / 1,715 ms | 24.6 ms | 0.75 | 0.449 |
| 8 | 76 ms | 1,386 / 1,628 / 1,688 ms | 23.6 ms | 5.83 | 0.058 |
| 16 | 87 ms | 1,496 / 1,716 / 1,817 ms | 25.2 ms | 10.38 | 0.032 |
| 64 | 155 ms | 2,200 / 2,789 / 2,918 ms | 38.6 ms | 27.57 | 0.012 |

- **Against the untuned base with its long prompt** (bf16, cache on, guided, 64 at once):
  18.08 → **27.57 requests/s**, p95 6.2 s → **2.8 s**. The shorter prompt is the gain: 1,019 → 325
  input tokens per request.
- **Guidance is free for the tuned model**: guided and unguided rows match to within noise, because
  the adapter already writes the schema (0% invalid on dev). The untuned model needed guidance.
- **Prefix caching still matters at load**: 64 at once, cache off 11.36 → on 27.57 requests/s.
- **The LoRA cost**: time per output token 24.6 ms against the plain base's 19.2 ms (about 28% more)
  at one call. Merging the adapter into the weights removes it; the merged bench was planned in this
  run but cut by the time limit (below).
- **Break-even against Nova Micro**: at 325 in / 53 out tokens, Nova costs **$0.019 per 1,000
  requests**, so this box is cheaper only above a steady **17.8 requests/s**; it served 27.6.

## Limits

- 60 dev questions, one run. The sealed set (G3) was not run here.
- Not measured, because of the 45-minute limit: the merged adapter, and 4-bit with LoRA.
- The first box of this run (i-035593046bf624126) did no work: `run.sh` had been saved with Windows
  line endings and failed on its first line (`set: pipefail: invalid option name`). It ran 53
  minutes before it was replaced. The scripts are LF now; the repo's `.gitattributes` keeps them LF.

## Teardown proof (adapter run)

Billed: i-035593046bf624126 08:48:23-09:40:59 UTC (53 min, idle, about $1.06) and
i-01ac41ffa2f240357 09:46:12-10:28:41 UTC (42 min, about $0.86): **about $1.91** for this run,
under its $3 cap. Base run plus adapter run: **about $2.74** of EC2 in total.

```
$ terraform destroy -var run_id=adapter-2026-12-10 -var adapters=...     # 2026-12-10T10:33:56Z
Destroy complete! Resources: 19 destroyed.
$ terraform state list | wc -l
0
$ aws ec2 describe-instances --filters Name=tag:env,Values=finetune-evidence
i-035593046bf624126  terminated  2026-12-10T08:48:23+00:00  User initiated (2026-12-10 09:40:59 GMT)
i-01ac41ffa2f240357  terminated  2026-12-10T09:46:12+00:00  User initiated (2026-12-10 10:28:41 GMT)
$ aws ec2 describe-instances --filters Name=tag:env,Values=finetune-evidence \
    Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down
[]
$ aws ec2 describe-vpcs --filters Name=cidr,Values=10.41.0.0/16
[]
$ aws iam get-role --role-name aref-vllm-bench-box
NoSuchEntity
```

The adapters stay in S3 under `finetune/adapters/`; results and logs under
`evidence/vllm/adapter-2026-12-10/results/`.
