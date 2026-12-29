#!/bin/bash
# The benchmark run on the GPU box (fetched from S3 by user-data; reads /etc/bench.env).
#
#   install vLLM (+ llm-compressor in its own venv) -> download the pinned model
#   -> for each mode: serve on localhost with prefix caching on, bench; off, bench
#   -> results and logs to s3://$BUCKET/$RUN_PREFIX/ after every step -> power off (= terminate)
#
# Modes: bf16 | w4a16 (quantised here; if that fails, bitsandbytes 4-bit, recorded as bnb4)
#        adapter: the tuned adapters ($ADAPTERS = "name=s3://...,name=s3://...") served as LoRA on the
#          16-bit base -> score the arms on the DEV questions (arms.py, from reader_bundle.tgz) -> bench
#          $BENCH_ADAPTER (LoRA, then merged into the base) with its prod prompt (READER_PROMPT) ->
#          if HOLD=yes: keep serving and wait for control/run_sealed (the G3 order) until the hard stop.
set -uo pipefail
source /etc/bench.env
export HOME=/root PATH=/root/.local/bin:$PATH AWS_DEFAULT_REGION=$REGION
W=/opt/bench
LOG=/var/log/bench.log
S3="s3://$BUCKET/$RUN_PREFIX"
mkdir -p "$W/results"
exec > >(tee -a "$LOG") 2>&1

status() {
  echo "$(date -u +%FT%TZ) $*" | tee -a "$W/status.txt"
  aws s3 cp "$W/status.txt" "$S3/status.txt" --only-show-errors
  aws s3 cp "$LOG" "$S3/bench.log" --only-show-errors
}
push() { aws s3 cp "$W/results" "$S3/results" --recursive --only-show-errors; }
finish() {
  rc=$?
  push
  status "EXIT rc=$rc"
  shutdown -h +1
}
trap finish EXIT

T0=$(date +%s)
status "START modes=[$MODES] model=$MODEL_ID@$MODEL_REV"
aws s3 cp "s3://$BUCKET/$INPUTS/" "$W/" --recursive --only-show-errors
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$W/results/gpu.csv"

curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv /opt/vllm --python 3.12 && uv pip install --python /opt/vllm/bin/python vllm httpx bitsandbytes
VLLM_VERSION=$(/opt/vllm/bin/python -c 'import vllm; print(vllm.__version__)')
status "vllm $VLLM_VERSION installed"
/opt/vllm/bin/python - <<PY
from huggingface_hub import snapshot_download
snapshot_download("$MODEL_ID", revision="$MODEL_REV", local_dir="/opt/models/bf16")
PY
status "model downloaded"

LORA_MODULES=()
if [ -n "${ADAPTERS:-}" ]; then
  IFS=',' read -ra PAIRS <<< "$ADAPTERS"
  for pair in "${PAIRS[@]}"; do
    name=${pair%%=*}
    uri=${pair#*=}
    aws s3 cp "$uri" "/opt/adapters/$name" --recursive --only-show-errors && status "adapter $name fetched"
    LORA_MODULES+=("$name=/opt/adapters/$name")
  done
  mkdir -p /opt/repo && tar -xzf "$W/reader_bundle.tgz" -C /opt/repo
  /opt/vllm/bin/python -c "import sys; sys.path.insert(0, '/opt/repo')
from agentic_reporting.agents.sales_chat.read_request import READER_PROMPT
open('$W/reader_system.txt', 'w', encoding='utf-8').write(READER_PROMPT)"
fi

QUANT=none
quantise() {
  [ -d /opt/models/w4a16 ] && return 0
  uv venv /opt/llmc --python 3.12 && uv pip install --python /opt/llmc/bin/python llmcompressor \
    && /opt/llmc/bin/python "$W/quantise_w4a16.py" /opt/models/bf16 /opt/models/w4a16 \
      > "$W/results/quantise.log" 2>&1
}

SPID=""
serve() {  # $1 dir, $2 cache on|off, $3 tag, rest = extra vllm args
  local dir=$1 cache=$2 tag=$3
  shift 3
  local cflag=--enable-prefix-caching
  [ "$cache" = off ] && cflag=--no-enable-prefix-caching
  /opt/vllm/bin/vllm serve "$dir" --served-model-name reader-base --port 8000 \
    --max-model-len 8192 --gpu-memory-utilization 0.90 --max-num-seqs 64 "$cflag" "$@" \
    > "$W/results/server_${tag}_cache-${cache}.log" 2>&1 &
  SPID=$!
  for _ in $(seq 1 180); do
    curl -sf localhost:8000/health >/dev/null && return 0
    kill -0 "$SPID" 2>/dev/null || return 1
    sleep 5
  done
  return 1
}
stop() {
  [ -n "$SPID" ] && kill "$SPID" 2>/dev/null && wait "$SPID" 2>/dev/null
  SPID=""
  sleep 5
}

SYSTEM_ARGS=()
bench_mode() {  # $1 tag, $2 dir, $3 served model name, rest = extra vllm args
  local tag=$1 dir=$2 model=$3
  shift 3
  for cache in on off; do
    if serve "$dir" "$cache" "$tag" "$@"; then
      status "serving $tag cache=$cache"
      /opt/vllm/bin/python "$W/bench.py" --prompts "$W/bench_prompts.json" --precision "$tag" \
        --prefix-cache "$cache" --model "$model" --concurrency "$CONCURRENCY" "${SYSTEM_ARGS[@]}" \
        --out "$W/results/cells_${tag}_cache-${cache}.json" || status "bench FAILED $tag cache=$cache"
    else
      status "server FAILED $tag cache=$cache"
    fi
    stop
    push
    status "done $tag cache=$cache"
  done
}

BENCH_ADAPTER=${BENCH_ADAPTER:-reader-rw}
LORA=(--enable-lora --max-loras 3 --max-lora-rank 64 --lora-modules "${LORA_MODULES[@]}")
arms() {  # $1 questions file, $2 arms, $3 out, rest = extra args
  (cd /opt/repo && PYTHONPATH=/opt/repo /opt/vllm/bin/python -m finetuning.reader.arms --questions "$1" \
    --arms "$2" --vllm-url http://127.0.0.1:8000 --vllm-base-model reader-base --out "$3" --max-usd 1 \
    "${@:4}") > "$W/results/arms_$(basename "$3" .json).log" 2>&1
}

adapter_run() {
  # 1. score on the dev questions (the sealed set is not on this box)
  if serve /opt/models/bf16 on lora "${LORA[@]}"; then
    status "serving base + LoRA (${LORA_MODULES[*]})"
    arms eval/datasets/golden/chat_plain_dev_adventureworks.json "${DEV_ARMS:-qwen_few,qlora_pilot,qlora_full,qlora_rw}" \
      "$W/results/reader_qlora_dev.json" && status "dev scored" || status "dev scoring FAILED"
  else
    status "server FAILED base + LoRA"
  fi
  stop
  push
  # 2. the serving matrix for the prod-shaped tuned reader, with its prod prompt (~320 tokens)
  SYSTEM_ARGS=(--system-file "$W/reader_system.txt")
  bench_mode bf16+lora /opt/models/bf16 "$BENCH_ADAPTER" "${LORA[@]}"
  if [ ! -d /opt/models/merged ]; then
    uv pip install --python /opt/llmc/bin/python peft 2>/dev/null \
      || { uv venv /opt/llmc --python 3.12 && uv pip install --python /opt/llmc/bin/python transformers peft accelerate; }
    /opt/llmc/bin/python "$W/merge_lora.py" /opt/models/bf16 "/opt/adapters/$BENCH_ADAPTER" /opt/models/merged \
      > "$W/results/merge.log" 2>&1 || status "merge FAILED"
  fi
  [ -d /opt/models/merged ] && bench_mode bf16-merged /opt/models/merged reader-base
  SYSTEM_ARGS=()
  # 3. hold (HOLD=yes only): serve base + LoRA and wait for the G3 order (control/run_sealed)
  [ "${HOLD:-no}" = yes ] || return 0
  serve /opt/models/bf16 on hold "${LORA[@]}" && status "HOLDING: serving reader-full; waiting for control/run_sealed"
  while true; do
    if aws s3 cp "$S3/control/run_sealed" "$W/run_sealed" --only-show-errors 2>/dev/null; then
      aws s3 cp "$S3/control/chat_plain_final_adventureworks.json" \
        /opt/repo/eval/datasets/golden/chat_plain_final_adventureworks.json --only-show-errors
      status "sealed run ordered: arms=$(cat "$W/run_sealed")"
      arms eval/datasets/golden/chat_plain_final_adventureworks.json "$(cat "$W/run_sealed")" \
        "$W/results/reader_qlora_sealed.json" --once-marker "$W/results/sealed_once.json" \
        && status "sealed scored" || status "sealed scoring FAILED"
      push
      break
    fi
    sleep 30
  done
  stop
}

for mode in $MODES; do
  case $mode in
    bf16) bench_mode bf16 /opt/models/bf16 reader-base ;;
    w4a16)
      if quantise; then
        QUANT="llm-compressor W4A16 (RTN, group 128)"
        status "quantised: $QUANT"
        bench_mode w4a16 /opt/models/w4a16 reader-base
      else
        QUANT="bitsandbytes 4-bit (fallback: llm-compressor failed, see quantise.log)"
        status "quantise FAILED, falling back: $QUANT"
        bench_mode bnb4 /opt/models/bf16 reader-base --quantization bitsandbytes
      fi
      ;;
    adapter) adapter_run ;;
    *) status "unknown mode $mode" ;;
  esac
done

cat > "$W/results/meta.json" <<JSON
{"model": "$MODEL_ID", "revision": "$MODEL_REV", "vllm": "$VLLM_VERSION", "modes": "$MODES",
 "quantisation": "$QUANT", "adapters": "${ADAPTERS:-}", "concurrency": "$CONCURRENCY",
 "box_seconds_to_here": $(( $(date +%s) - T0 ))}
JSON
status "ALL DONE"
