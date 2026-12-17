"""The review's fixed numbers and word lists, in one place.

These were fixed before any review was run and are not tuned: with 9 backtest origins on
35 months of data, any threshold picked by looking at results would be judged on the same
months that picked it (the same reason ``forecasting/config.py`` gives).

* ``GAIN_PCT``: a non-champion model whose WAPE on the series is at least this much lower,
  relative, earns "raise this series at the next model review". It is the promotion gate's
  own margin (``forecasting.config.GATE_MIN_WAPE_GAIN``), read, never retyped: a review never
  asks for less than the gate itself would.
* ``WATCH_TIMES``: a miss at least this many times the champion's typical one-month miss on
  the series is unusual: "watch this series".
* ``CLOSER_SHARE``: a model "missed by less than half as much" when its miss is under this
  share of the champion's.

One rule here is not a threshold and was added later (17 Dec 2026), so it is named apart:

* ``SIGN_OFF``: the verdicts that wait for a demand planner. Only "raise this series at the
  next model review" asks people to do something, so only that one needs a person's
  signature. "Keep" and "watch" ask for nothing: the agent completes those reviews itself.
  It changes no number and no verdict: the same 14 reviews give the same 14 verdicts.
"""

from __future__ import annotations

from forecasting.config import GATE_MIN_WAPE_GAIN, MIN_SCALE

GAIN_PCT = 100 * GATE_MIN_WAPE_GAIN      # 5.0
WATCH_TIMES = 2.0
CLOSER_SHARE = 0.5

SIGN_OFF = frozenset({"re_evaluate"})

# A month with no sales has no percent miss. Percents are taken against at least one unit,
# the backtest's own floor for a series' scale (``config.MIN_SCALE``).
UNIT_FLOOR = MIN_SCALE

# Integrity check 2: the re-test must give back the stored one-month-ahead forecast. The store
# rounds each bottom series to whole units before summing up the levels, so a match is within
# one unit or 0.5%, whichever is larger.
MATCH_UNITS = 1.0
MATCH_SHARE = 0.005

# The note a model writes for the demand planner, and what code checks in it.
NOTE_MAX_SENTENCES = 3
NOTE_MAX_WORDS = 80
CAUSE_WORDS = ("because", "due to", "caused by", "driven by", "as a result of", "thanks to")
# The agent never changes a production forecast; the note may not say it did or will.
CHANGE_WORDS = (r"\b(changed|replaced|switched|retrained|updated|promoted|demoted|overrode)\b",
                r"\bwill (change|replace|switch|retrain|update|promote|demote|override)\b")

# A review exists only because the actual fell outside the band. A note that says "within the
# band" or "inside the band" states the opposite of the record, with numbers that are all true.
# Found in the first real run (16 Dec 2026): a model wrote "performed within the 80% band".
INSIDE_WORDS = (r"\b(within|inside)\b[^.!?]*\bband\b",)

# Each verdict's own phrase (the note must say it) and the words that would name another.
PHRASES = {"keep": "keep the champion", "watch": "watch this series",
           "re_evaluate": "raise this series at the next model review"}
NAMES = {"keep": r"\bkeep\b", "watch": r"\bwatch\b", "re_evaluate": r"\braise\b|\bre-?evaluat"}
