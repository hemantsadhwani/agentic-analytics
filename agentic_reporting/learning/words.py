"""One word a person typed: how it is compared, and whether it may be saved at all. No model.

A saved word is a trace of what somebody typed, so as little as works is kept, and it is screened
BEFORE it is stored. A word is only a candidate when it is the ONE thing in the question the product
did not know (``only_unknown``). Several words together must stand where a name stands
(``stands_as_a_term``): "what was till takings in ...", not "what did ann lee buy in ...". Then
``reason_not_to_save`` throws away, never masks: an e-mail address, a number that could be a phone
or an order, an order to the assistant, a long phrase, and what looks like a person's name.

No rule of shape can tell every name from every word: "sunitha" in small letters looks like a word.
What stops it is that a word is stored only when the same person then said what it means
(``corrections.py``), and that is rare for a person's name. It is not impossible.

Only Latin letters: the product reads no other script, so it cannot say what is unknown in one.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from agentic_reporting.prompt_guard import question_order
from agentic_reporting.schema_graph import stem, tokens

MAX_WORDS = 4
MAX_CHARS = 40
MAX_DIGITS = 3                    # "bike24" may be a word; "4711" may be somebody's order
_PIECE = re.compile(r"[^\W_]+")
# A sign can be the whole difference between two measures: "GM" and "GM%", "PL" and "P&L". So a sign is a
# part of the word like its letters, and is never taken off.
_SIGNS = "%‰+&#$€£¥"
KEY_PIECE = re.compile(rf"[^\W_]+|[{_SIGNS}]")
_TYPED_WORD = re.compile(r"[#$€£¥]?[^\W_]+(?:[-'’][^\W_]+)*(?:[+#]|\s?[%‰])*")
# What may stand next to a word without making it another word: a space, a quote, a full stop. Not "/unit",
# "_pct", "-x" or " %".
_ALONE_BEFORE = re.compile(r"(?:^|[\s\"'‘’“”«(\[{,;:!?…–—])$")
_SUM_BEFORE = re.compile(r"[/*+=×÷%‰]\s*$")
_ALONE_AFTER = re.compile(r"(?!\s*[/*+=×÷%‰])(?:$|[\s\"'‘’“”»)\]},;:!?…–—]|\.(?!\w))")
_SHORT_FORMS = re.compile(r"[A-Z]{2,}s")
_POSSESSIVE = re.compile(r"['’]s$", re.IGNORECASE)
_TITLES = frozenset({"mr", "mrs", "ms", "dr", "prof", "herr", "frau", "monsieur", "madame", "sir"})
_ABOUT_A_PERSON = frozenset({
    "my", "mine", "his", "her", "hers", "their", "your", "wife", "husband", "son", "daughter", "mother",
    "father", "brother", "sister", "friend", "boss", "manager", "colleague", "employee", "customer",
    "client", "patient", "person", "named", "called"})
# What stands before and after a term in a question the product can read.
_TERM_BEFORE = re.compile(
    r"^\W*(?:and\s+|show(?:\s+me)?\s|give\s+me\s|compare\s|what(?:['’]s|\s+(?:was|were|is|are))\s|"
    r"how\s+(?:much|many)\s)?(?:\s*(?:the|our|total)\s)*\s*$|\b(?:of|for|from|on|in)\s+(?:(?:the|our)\s+)?$",
    re.IGNORECASE)
_TERM_AFTER = re.compile(
    r"^\s*(?:$|[?.!,;]|(?:in|for|during|by|per|from|between|since|over|last|this|and|did|were|was|sold|vs|"
    r"compared)\b)", re.IGNORECASE)


def word_key(phrase: str) -> str:
    """What two spellings must share to be the same word: "Sell-Outs" and "sell out" → "sell out". A sign
    stays: "GM%" → "gm %"."""
    text = _POSSESSIVE.sub("", unicodedata.normalize("NFKC", phrase).strip()).lower()
    return " ".join(stem(piece) for piece in KEY_PIECE.findall(text))


def bare(phrase: str) -> str:
    """The word without its spaces, hyphens and accents: "no-pat", "nopat" and "No Pat" are one word when
    a person has said no to it. Wider than ``word_key`` on purpose: it only ever stops a word."""
    plain = unicodedata.normalize("NFKD", "".join(word_key(phrase).split()))
    return "".join(ch for ch in plain if not unicodedata.combining(ch))


def typed_as_one(phrase: str) -> bool:
    """"sell-in" is typed as one word; "sell in" and "sell/in" are two."""
    return _TYPED_WORD.fullmatch(phrase) is not None


def letters(phrase: str) -> str:
    """The phrase's letters, digits and signs alone: "Road-250 Red" → "road250red"."""
    return "".join(KEY_PIECE.findall(unicodedata.normalize("NFKC", phrase).lower()))


@dataclass(frozen=True)
class TypedWord:
    """One word as typed ("sell-out" is one), and where it stands in the message."""

    text: str
    start: int
    end: int

    @property
    def key(self) -> str:
        return word_key(self.text)


def typed_words(message: str) -> list[TypedWord]:
    return [TypedWord(m.group(0), m.start(), m.end()) for m in _TYPED_WORD.finditer(message)]


def unknown_phrases(question: str, unexplained: Iterable[str]) -> list[TypedWord]:
    """The words behind ``unexplained`` (the linker's word stems), in the person's own spelling.
    Unknown words next to each other are one phrase."""
    unknown = set(unexplained)
    phrases: list[TypedWord] = []
    previous_unknown = False
    for word in typed_words(question):
        is_unknown = bool(set(tokens(word.text)) & unknown)
        if is_unknown and previous_unknown:
            start = phrases[-1].start
            phrases[-1] = TypedWord(question[start:word.end], start, word.end)
        elif is_unknown:
            phrases.append(word)
        previous_unknown = is_unknown
    return phrases


def stands_alone(text: str, start: int, end: int) -> bool:
    """Is this part of ``text`` a word by itself? "GM" is not one in "GM%", "GM / unit" or "GM_pct"."""
    before = text[:start]
    return bool(_ALONE_BEFORE.search(before) and not _SUM_BEFORE.search(before)
                and _ALONE_AFTER.match(text[end:]))


def _apart(text: str) -> bool:
    """Is there a tab, a slash or a full stop between the words, and not only a space or a hyphen?"""
    return not typed_as_one(text) and not all(map(typed_as_one, text.split(" ")))


def find_word(question: str, key: str, *, as_one: bool = False, alone: bool = True) -> TypedWord | None:
    """The first place where ``key``'s words stand together in ``question``, or None. ``as_one``: only
    where they are typed as one word: "sell-in", and not the "sell in" of "what did we sell in 2012".
    ``alone``: only where nothing next to them makes another word (``stands_alone``)."""
    wanted = key.split()
    pieces = [(stem(m.group(0).lower()), m.start(), m.end()) for m in KEY_PIECE.finditer(question)]
    for first in range(len(pieces) - len(wanted) + 1):
        run = pieces[first:first + len(wanted)]
        start, end = run[0][1], run[-1][2]
        text = question[start:end]
        if [piece[0] for piece in run] != wanted or _apart(text) or (as_one and not typed_as_one(text)):
            continue
        if stands_alone(question, start, end) or not alone:
            return TypedWord(text, start, end)
    return None


def only_unknown(question: str, unknown: list[str]) -> TypedWord | None:
    """The one word or phrase of the question the product did not know. None when there are more, or when
    the question has letters of another script: those are unknown too, and nobody has counted them."""
    if len(unknown) != 1 or not all(map(_latin, filter(str.isalpha, question))):
        return None
    return find_word(question, word_key(unknown[0]))


def _latin(letter: str) -> bool:
    return unicodedata.name(letter, "").startswith("LATIN")


def stands_as_a_term(question: str, word: TypedWord) -> bool:
    """Several words are saved as one term only where a term can stand; one word may stand anywhere."""
    if typed_as_one(word.text):
        return True
    before, after = question[:word.start], question[word.end:]
    return bool(_TERM_BEFORE.search(before) and _TERM_AFTER.search(after))


# --- the screen ---------------------------------------------------------------------------------

class CapitalNouns(BaseModel):
    """Countries whose language writes every noun with a capital letter, and the signs of a person's name that
    stay there (``specs/learning.yaml``). Compared without accents."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    countries: frozenset[str]
    first_names: frozenset[str]
    before_a_name: frozenset[str]


def reason_not_to_save(word: TypedWord, question: str, first_names: frozenset[str],
                       capital_nouns: CapitalNouns | None = None) -> str | None:
    """Why this word must not be stored (one plain word), or None when it may. ``capital_nouns``: only for a
    question about such countries and no other."""
    from agentic_reporting.ingest.checks import find_pii
    pieces = _PIECE.findall(word.text)
    if len(pieces) > MAX_WORDS or len(word.text) > MAX_CHARS:
        return "long"
    if not any(len(piece) > 1 and any(map(str.isalpha, piece)) for piece in pieces):      # "B2B" is a word
        return "not a word"
    if sum(ch.isdigit() for ch in word.text) > MAX_DIGITS or _in_an_address(word, question):
        return "number or address"
    if find_pii(_around(word, question)):
        return "personal data"
    if question_order(word.text):
        return "order"
    if _looks_like_a_name(word, question, first_names):
        return "name"
    if capital_nouns is not None:
        return "name" if _names_a_person(word, question, first_names, capital_nouns) else None
    return "name" if _has_a_capital(word, question) else None


def _around(word: TypedWord, question: str) -> str:
    """The word with the unbroken text it is part of: "jane" in "jane@example.org"."""
    start = question.rfind(" ", 0, word.start) + 1
    end = question.find(" ", word.end)
    return question[start:end if end >= 0 else len(question)]


def _in_an_address(word: TypedWord, question: str) -> bool:
    around = _around(word, question)
    return "@" in around or "://" in around or "www." in around.lower()


def _looks_like_a_name(word: TypedWord, question: str, first_names: frozenset[str]) -> bool:
    """A listed first name, a word after a title, or a possessive."""
    if any(piece in first_names for piece in word.key.split()):
        return True
    before = _PIECE.findall(question[:word.start])
    if before and before[-1].lower() in _TITLES | _ABOUT_A_PERSON:
        return True
    if any(piece.lower() in _ABOUT_A_PERSON for piece in _PIECE.findall(word.text)):
        return True
    return bool(_POSSESSIVE.search(word.text) or _POSSESSIVE.match(question[word.end:word.end + 2]))


def _has_a_capital(word: TypedWord, question: str) -> bool:
    """A capital letter where an English sentence would not have one. Capitals only ("DTC") are an
    abbreviation, not a name, and so is their plural ("MTBs")."""
    before = question[:word.start].rstrip()
    starts_a_sentence = not _PIECE.search(before) or before[-1:] in ".?!:"
    capitals = [piece for piece in _PIECE.findall(word.text)
                if piece[0].isupper() and not piece.isupper() and not _SHORT_FORMS.fullmatch(piece)]
    return len(capitals) > 1 if starts_a_sentence else bool(capitals)


def _names_a_person(word: TypedWord, question: str, first_names: frozenset[str], rule: CapitalNouns) -> bool:
    """Where every noun has a capital: does anything else say that this is a person? A first name of either
    list, or a word before it such as "mein" or "namens". A capital still counts in several words together,
    and in "Müllers sales": German writes this possessive without an apostrophe. "Sales of Trikots in Germany"
    is only a plural."""
    names = {bare(name) for name in first_names | rule.first_names}
    before = _PIECE.findall(question[:word.start])
    if bare(word.text) in names or (before and _plain(before[-1]) in map(_plain, rule.before_a_name)):
        return True
    several = len(_PIECE.findall(word.text)) > 1
    possessive = word.text.endswith("s") and _TERM_AFTER.match(question[word.end:]) is None
    return (several or possessive) and _has_a_capital(word, question)


def _plain(text: str) -> str:
    """Small letters without accents: "Fräulein" → "fraulein"."""
    apart = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in apart if not unicodedata.combining(ch))
