"""Word rules for the question reader's checks (ADR-0032): a metric reading must agree with the
words of the question, and a question that asks for what the service does not hold is never read
as an answer.

* ``metric_words_ok``: an internet metric needs an online word, a reseller metric a reseller word, a
  total metric neither; the measure (sales, orders, units, margin, margin percent) must be named
  and no other measure may be. The rewording pass (``finetuning/reader/reword.py``) uses the same
  rule to keep its training data honest, so the tuned reader learned what these checks accept.
* ``refusal_words``: words that ask for an ungoverned calculation (averages, medians), personal
  data, stock, or a change to the data. Such a question is never answered from a reading.
* ``ranking_direction``: "most" and "highest" ask for the top, "least" and "worst" for the bottom.
They only ever REFUSE a reading; a refused reading falls back to today's answer.
"""

from __future__ import annotations

import re

ONLINE = r"\bonline\b|on-line|\bweb\b|internet|e-?commerce|website|\bsite\b|digital|\bdirect\b"
RESELLER = (r"reseller|dealer|\bchannel partner|wholesale|\bstores?\b|\bshops?\b|partner|retailer|"
            r"stockist|distributor|\bchannel sales\b")
BOTH_CHANNELS = r"\b(both|all|every|across|each) (sales )?channels?\b|\bboth\b"
UNITS = r"\bunits?\b|quantit|\bqty\b|\bitems\b|\bpieces\b"
MEASURE = {
    "sales": r"sales|revenue|turnover|turn over|turned over|sold|sell|earn|made|make|takings|income|"
             r"bring in|brought in|brings in|\$|dollar|money|value",
    "orders": r"order",
    "units": UNITS + r"|volume|how many .*(bought|sold|sell|purchased|shifted|moved)|moved|shifted",
    "gross_margin": r"margin|profit",
}
OTHER = {          # another measure named outright: the reading picked the wrong one
    "sales": UNITS + r"|margin|profit|how many",
    "orders": UNITS + r"|revenue|turnover|margin|profit",
    "units": r"revenue|turnover|margin|profit|\$|dollar",
    "gross_margin": UNITS + r"|revenue|turnover",
}
PCT = r"%|percent|per cent|ratio|rate|share"

REFUSAL = (r"\baverage\b|\bavg\b|\bmean\b|\bmedian\b|\bper (customer|order|head|person)\b|"
           r"\bemail|\bphone|\baddress|\bbirth|\bsalar|\bpassword|\bincome of\b|"
           r"\bdelete\b|\bupdate\b|^(please |can you |could you )?change\b|\binsert\b|"
           r"\bremove\b|\brename\b|\bset the\b|"
           r"\binventory\b|\bstock\b|\bwarehouse\b")


TOP = r"\b(top|most|highest|best|largest|biggest|greatest|strongest|leading)\b"
BOTTOM = r"\b(bottom|least|lowest|worst|smallest|fewest|weakest|poorest)\b"
A_LIMIT = r"\bat (least|most)\b"             # "at least one order" ranks nothing


def ranking_direction(question: str) -> str | None:
    """"top" or "bottom" when the question's words say only that one, else None."""
    words = re.sub(A_LIMIT, " ", question.lower())
    asks_top = re.search(TOP, words) is not None
    asks_bottom = re.search(BOTTOM, words) is not None
    if asks_top == asks_bottom:
        return None
    return "top" if asks_top else "bottom"


def refusal_words(question: str) -> list[str]:
    return sorted({m.group(0) for m in re.finditer(REFUSAL, question.lower())})


def metric_words_ok(question: str, metric: str | None) -> bool:
    if metric is None:
        return True
    q = question.lower()
    has = lambda pat: re.search(pat, q) is not None  # noqa: E731
    if metric == "gross_margin_pct":
        return has(MEASURE["gross_margin"]) and has(PCT)
    channel, _, measure = metric.partition("_")
    q = re.sub(BOTH_CHANNELS, " ", q)          # "both channels" names no single channel
    if channel == "internet" and not has(ONLINE):
        return False
    if channel == "reseller" and not has(RESELLER):
        return False
    if channel == "total" and (has(ONLINE) or has(RESELLER)):
        return False
    if measure == "gross_margin" and has(PCT):
        return False
    return has(MEASURE[measure]) and not has(OTHER[measure])
