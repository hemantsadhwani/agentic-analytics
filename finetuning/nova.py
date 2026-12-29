"""Every fixed number of the fine-tuning experiment, in one place, each with its reason.

The thresholds are fixed BEFORE training, in ADR-0027. Changing one after seeing a result
would let the result pick its own bar, so a change here needs a new ADR line first.
"""

from __future__ import annotations

from typing import Any

# --- the time split (never random: a report month in training leaks its neighbours) ---------
REPLAY_FIRST = "2012-01"        # the first report month of the replay (Jan 2012)
TRAIN_LAST = "2013-03"          # train on report months up to and including Mar 2013
TEST_FIRST = "2013-04"          # test on Apr 2013 ...
TEST_LAST = "2013-11"           # ... to Nov 2013, the last month both channels have data

# --- grades -----------------------------------------------------------------------------------
GOLD, SILVER, BRONZE = "gold", "silver", "bronze"
GRADES = (GOLD, SILVER, BRONZE)
REVIEWED = (GOLD, SILVER)       # a person saw these; bronze no person saw

# --- metrics ----------------------------------------------------------------------------------
# A draft within this normalised word edit distance of the approved text "would be approved
# unchanged": at most 1 word in 10 differs. Fixed, not tuned.
UNCHANGED_MAX_DISTANCE = 0.10
RETRIEVED_EXAMPLES = 3          # B2: approved sections from the TRAIN split shown as examples

# --- the gate (review section D6, fixed in ADR-0027) ------------------------------------------
G1_MIN_REVIEWED = 100           # reviewed sections (gold + silver), after drops
G1_MIN_EDITED = 30              # of them edited by a person (gold)
G2_MAX_UNCHANGED = 0.80         # B2 must leave a gap: under 80% of test sections "unchanged"
G3_MIN_RELATIVE_GAIN = 0.20     # FT's mean edit distance at least 20% lower than B2's

# --- the training job: Amazon Nova Micro on Bedrock ---------------------------------------------
# Fine-tuning Nova Micro and on-demand use of the tuned model are offered in US East
# (N. Virginia) only, not Mumbai. Sources (read 2026-12-05):
#   https://docs.aws.amazon.com/bedrock/latest/userguide/custom-model-supported.html
#   https://docs.aws.amazon.com/bedrock/latest/userguide/deploy-custom-model-on-demand.html
NOVA_REGION = "us-east-1"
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
TAG = {"key": "project", "value": "agentic-ref"}

# --- prices: Nova Micro, us-east-1, read 6 Dec 2026 ---------------------------------------------
# Source: the AWS Price List API (service AmazonBedrock, region us-east-1), usage types
# USE1-NovaMicro-Customization-Training, -Customization-Storage, -input-tokens, -output-tokens and
# their -custom-model rows. The pricing page's tables load in the browser, so they were read there.
# Prices change: read them again before a paid run and update the date above.
NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS: float | None = 0.001   # tokens x epochs
NOVA_MICRO_STORAGE_USD_PER_MONTH: float | None = 1.95         # per custom model kept
# On-demand calls: the custom-model rows carry the same prices as the base model's, as the
# pricing page says ("priced the same as base Nova inference"). Pass these to
# ``finetuning.section_writer.evaluate --ft-price-in/--ft-price-out`` (USD per 1M tokens).
NOVA_MICRO_IN_USD_PER_1M = 0.035
NOVA_MICRO_OUT_USD_PER_1M = 0.14

# --- the as-of copies of the warehouse (bronze and the review replay) --------------------------
# The report month is not an input: the SQL finds it from the data. To replay a past month,
# a copy of the warehouse keeps only orders up to the end of that month.
ASOF_TABLES = ("FactInternetSales", "FactResellerSales")
ASOF_DATE_COLUMN = "OrderDate"


def as_dict() -> dict[str, Any]:
    """The experiment's settings as plain values (stored in every manifest and result)."""
    return {
        "train_last": TRAIN_LAST, "test_first": TEST_FIRST, "test_last": TEST_LAST,
        "replay_first": REPLAY_FIRST, "unchanged_max_distance": UNCHANGED_MAX_DISTANCE,
        "retrieved_examples": RETRIEVED_EXAMPLES, "g1_min_reviewed": G1_MIN_REVIEWED,
        "g1_min_edited": G1_MIN_EDITED, "g2_max_unchanged": G2_MAX_UNCHANGED,
        "g3_min_relative_gain": G3_MIN_RELATIVE_GAIN,
    }
