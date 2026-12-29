"""Amazon Nova Micro fine-tuning on Bedrock: its limits, defaults and prices, each with its source."""

from __future__ import annotations

# --- the training job: Amazon Nova Micro on Bedrock ---------------------------------------------
# Fine-tuning Nova Micro and on-demand use of the tuned model are offered in US East
# (N. Virginia) only, not Mumbai. Sources (read 2026-12-05):
#   https://docs.aws.amazon.com/bedrock/latest/userguide/custom-model-supported.html
#   https://docs.aws.amazon.com/bedrock/latest/userguide/deploy-custom-model-on-demand.html
NOVA_BASE_MODEL = "amazon.nova-micro-v1:0:128k"
# Nova Understanding hyperparameters (API names, ranges, defaults), source:
#   https://docs.aws.amazon.com/bedrock/latest/userguide/custom-models-hp.html
#   epochCount 1..5 (default 2); learningRate 1e-6..1e-4 (default 1e-5);
#   learningRateWarmupSteps 0..100 (default 10; advice: dataset size / 640 for Micro).
EPOCHS = 2
LEARNING_RATE = 1e-5
WARMUP_DIVISOR = 640
# Dataset limits for Nova Micro: 8 to 20,000 samples, 32k context. Source:
#   https://docs.aws.amazon.com/nova/latest/userguide/fine-tune-prepare-data-understanding.html
NOVA_MIN_SAMPLES = 8
NOVA_MAX_SAMPLES = 20_000
NOVA_MAX_TOKENS = 32_000
CHARS_PER_TOKEN = 4             # a rough token count for estimates: characters / 4
# A prompt that contains one of these words fails the training job (the same page).
NOVA_RESERVED = ("User:", "Bot:", "Assistant:", "System:", "<image>", "<video>", "[EOS]")
TAG = {"key": "project", "value": "agentic-ref"}

# --- prices: Nova Micro, us-east-1, read 6 Dec 2026 ---------------------------------------------
# Source: the AWS Price List API (service AmazonBedrock, region us-east-1), usage types
# USE1-NovaMicro-Customization-Training, -Customization-Storage, -input-tokens, -output-tokens and
# their -custom-model rows. The pricing page's tables load in the browser, so they were read there.
# Prices change: read them again before a paid run and update the date above.
NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS: float | None = 0.001   # tokens x epochs
NOVA_MICRO_STORAGE_USD_PER_MONTH: float | None = 1.95         # per custom model kept
