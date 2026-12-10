"""Every fixed number of the question-reader data set, in one place, each with its reason.

Thresholds that decide training (G1) are fixed here BEFORE training and copied into ADR-0032.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WAREHOUSE = ROOT / "samples" / "adventureworks.sqlite"
DATA_DIR = ROOT / "finetuning" / "data" / "reader"

VERSION = "reader-v1"            # bump when the request schema or a family changes
SEED = 20261210                  # one seed: the same code and warehouse give the same files
ANCHOR = date(2014, 1, 28)       # the last order date in AdventureWorks; time words resolve on it

# --- sizes (per metric x kind cell; 13 metrics x 7 answer kinds = 91 cells) -----------------
TRAIN_PER_CELL = 80              # ~7,300 answer examples: "thousands, not hundreds" (plan rule)
VAL_PER_CELL = 8                 # in-distribution check while training (same families)
HELDOUT_PER_CELL = 8             # held-out templates, words and values: generalisation check
ASK_BACK = {"train": 700, "val": 70, "val_heldout": 70}
REFUSE = {"train": 1500, "val": 150, "val_heldout": 150}   # ~15% refusals, as in the test set

# --- held-out values: a value whose hash falls under this share never appears in train ------
HELDOUT_VALUE_SHARE = 0.15
HELDOUT_MIN_POOL = 10            # columns with fewer values (4 categories) are not held out

# --- G1 data gate (plan Part A; fixed before training) ----------------------------------------
G1_MIN_VERIFIED = 3000           # verified answer examples in train
G1_MIN_CELL = 15                 # every metric x kind cell in train

# --- the eval sets the generator must never overlap (exact match after normalising) ---------
# FINAL2: the second sealed set (10 Dec 2026), written after chat_plain_final was spent.
FINAL2 = ROOT / "eval" / "datasets" / "golden" / "chat_plain_final2_adventureworks.json"
EVAL_SETS = [
    ROOT / "eval" / "datasets" / "golden" / "chat_questions_adventureworks.json",
    ROOT / "eval" / "datasets" / "golden" / "chat_forecast_questions.json",
    ROOT / "eval" / "datasets" / "golden" / "chat_plain_dev_adventureworks.json",     # phase 3
    ROOT / "eval" / "datasets" / "golden" / "chat_plain_final_adventureworks.json",   # phase 3, spent
    FINAL2,                                                                           # phase 3, sealed
]

CHARS_PER_TOKEN = 4              # rough token estimate for the manifest; not a billing number
