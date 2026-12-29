"""Do two texts hold the same numbers? Code only.

A number is read whole, with its decimals and its minus sign, and a digit we cannot read makes the
answer "no".
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

_TOKEN_RE = re.compile(
    r"(?P<num>(?:(?<![\w)\]])[-\u2212\u2013])?\d+(?:[.,]\d+)*)|(?P<word>[^\W\d_]+)")
_GROUPED = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def _plain(text: str) -> str:
    """Compatibility forms folded (fullwidth digits become ASCII), lower case."""
    return unicodedata.normalize("NFKC", text).lower()


def has_odd_digits(text: str) -> bool:
    """A digit that is still not 0-9 after folding (another script, a superscript). We do not
    compare what we cannot read: a part that holds one is never confirmed."""
    return any(ch.isdigit() and not ch.isascii() for ch in _plain(text))


def words_and_numbers(text: str) -> list[str]:
    """Words and WHOLE numbers, in order. A number keeps its decimals and its minus sign
    ("2,294.99" is one token, never "2", "294", "99"), and a thousands comma is dropped only
    where the grouping is regular, so "2,294.99" equals "2294.99" but "1.500" is not "1,500".
    A hyphen inside a name ("Mountain-200") or a range ("2011-2013") is not a minus."""
    out: list[str] = []
    for m in _TOKEN_RE.finditer(_plain(text)):
        if m.group("word"):
            out.append(m.group("word"))
            continue
        num = m.group("num").replace("\u2212", "-").replace("\u2013", "-")
        out.append(num.replace(",", "") if _GROUPED.fullmatch(num) else num)
    return out


def is_number_token(token: str) -> bool:
    """A token of ``words_and_numbers`` that is a number."""
    return token[-1].isdigit()


def _numbers(text: str) -> Counter[str]:
    """Each number of the text, and how often it stands there."""
    return Counter(t for t in words_and_numbers(text) if is_number_token(t))


def cell_key(cell: str) -> str:
    """A cell reduced to its letters and digits, to pair the rows of two reads."""
    return "".join(words_and_numbers(cell))


def has_numbers(text: str) -> bool:
    """Any digit at all, in any script: a part with one makes a numeric claim."""
    return any(ch.isdigit() for ch in text)


def same_numbers(a: str, b: str) -> bool:
    """Both texts hold the same numbers, each as often, signs and decimals included."""
    return not has_odd_digits(a) and not has_odd_digits(b) and _numbers(a) == _numbers(b)


LABEL_WORDS = 3          # a number's label: the words written right before it, at most this many


def _labels(text: str) -> list[tuple[str, list[str]]]:
    """Each number of ``text`` in order, with the (at most ``LABEL_WORDS``) words right before
    it since the number before: "Road Bikes 2,443.35" -> [("2443.35", ["road", "bikes"])]."""
    out: list[tuple[str, list[str]]] = []
    words: list[str] = []
    for t in words_and_numbers(text):
        if is_number_token(t):
            out.append((t, words[-LABEL_WORDS:]))
            words = []
        else:
            words.append(t)
    return out


def numbers_seen(claim: str, other: str) -> bool:
    """A second look at the same picture saw every number of ``claim``, and nothing in it puts
    a number beside another number's label.

    Two captions never use the same sentences, so the words are not compared as a whole. But a
    value is only right beside the right label: "Mountain 2,319.99; Road 2,443.35" must not be
    confirmed by "Mountain 2,443.35; Road 2,319.99". A word that labels exactly one number in the
    claim belongs to that number ("mountain"; not "bikes", which labels all of them). If, in the
    second look, a number's label holds a word belonging to ANOTHER claim number and none of its
    own, the two looks disagree: not confirmed.

    Known limit: a second look written as a list ("Mountain, Road and Touring, with values x, y
    and z") puts no label right before its numbers, so it cannot show a swap; then only the
    numbers themselves are compared. Found on the real chart, 16 Dec 2026: requiring every label
    to be placed refused a correct caption written that way."""
    if has_odd_digits(claim) or has_odd_digits(other):
        return False
    mine, theirs = _labels(claim), _labels(other)
    if not {n for n, _ in mine} <= {n for n, _ in theirs}:
        return False
    owners: dict[str, set[str]] = {}
    for number, label in mine:
        for w in label:
            owners.setdefault(w, set()).add(number)
    own = {w: next(iter(ns)) for w, ns in owners.items() if len(ns) == 1}
    claimed = {n for n, _ in mine}
    for number, label in theirs:
        if number not in claimed:
            continue
        belongs = {own[w] for w in label if w in own}
        if belongs and number not in belongs:
            return False
    return True


def cells_agree(a: list[str], b: list[str]) -> bool:
    """Same number of cells, and each cell holds the same numbers as its twin. Compared cell by
    cell, so two numbers swapped inside one row are caught."""
    return len(a) == len(b) and all(same_numbers(x, y) for x, y in zip(a, b, strict=True))
