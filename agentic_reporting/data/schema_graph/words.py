"""Words: how a question and a table or column name are cut into the same word stems."""

from __future__ import annotations

import re

# Words that carry no schema meaning. Kept short and explicit so linking stays explainable.
STOP = frozenset([
    "a", "an", "the", "of", "in", "on", "for", "to", "by", "per", "and", "or", "with", "from", "at",
    "as", "is", "are", "was", "were", "be", "been", "did", "do", "does", "had", "has", "have",
    "what", "which", "who", "whom", "how", "many", "much", "we", "our", "us", "me", "show", "list",
    "give", "get", "got", "tell", "most", "highest", "lowest", "top", "least", "best", "worst",
    "largest", "smallest", "biggest", "earned", "made", "each", "all", "any", "there", "their",
    "it", "its", "than", "that", "were", "did", "can", "could", "would", "please", "about",
    "across", "include", "included", "includes", "including", "contain", "contains", "containing",
    "during", "between", "versus", "vs", "compare", "compared", "breakdown", "split", "overall",
    "total", "we", "go", "went", "look", "see",
])
# Time words: not linked to a node, but they count as understood (the SQL writer handles
# "last month" with the metric's time column).
TIME_WORDS = frozenset([
    "last", "latest", "previous", "prior", "current", "this", "month", "monthly", "week", "weekly",
    "year", "yearly", "quarter", "day", "daily", "today", "yesterday",
])
# Column-name parts too generic to link on by themselves.
GENERIC = frozenset({"id", "name", "at", "to", "of", "the", "is", "pct", "key", "english",
                     "alternate"})
# Star-schema prefixes: ``DimProduct`` is the product table, ``FactInternetSales`` internet sales.
TABLE_PREFIXES = frozenset({"dim", "fact"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def stem(word: str) -> str:
    """Crude singular: ``categories``→``category``, ``orders``→``order``, ``sales``→``sale``."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def split_camel(text: str) -> str:
    """``EnglishProductName`` → ``English Product Name``; ``order_date`` is unchanged."""
    return _CAMEL_RE.sub(" ", text)


def tokens(text: str) -> list[str]:
    """Lower-case word stems, stop words removed (``_``, ``-`` and CamelCase split). ``%`` is
    the word "percent": dropping it read "gross margin %" as the dollar metric (10 Dec 2026)."""
    text = split_camel(text).lower().replace("_", " ").replace("%", " percent ")
    return [stem(w) for w in _TOKEN_RE.findall(text) if w not in STOP]


def is_key(column: str) -> bool:
    """A surrogate or foreign key (``customer_id``, ``ProductKey``): linked only through joins."""
    return column == "id" or column.endswith("_id") or column.endswith("Key")


def is_label(column: str) -> bool:
    """A column that holds a name a person reads (``region_name``, ``EnglishProductName``)."""
    return column.endswith("_name") or (column.endswith("Name") and not is_key(column))


def in_order(phrase: list[str], words: list[str]) -> bool:
    """True if every word of ``phrase`` is in ``words``, in the same order (gaps allowed)."""
    it = iter(words)
    return bool(phrase) and all(w in it for w in phrase)


def contiguous(phrase: list[str], words: list[str]) -> bool:
    """True if ``phrase`` appears in ``words`` as one run, with no gap."""
    n = len(phrase)
    return bool(phrase) and any(words[i:i + n] == phrase for i in range(len(words) - n + 1))
