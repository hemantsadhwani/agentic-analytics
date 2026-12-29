"""Check every chunk before it may be indexed (ADR-0038). No LLM, no network.

    kept, quarantined = check(chunks)

Three checks, in this order, on what would be embedded (``chunk.body``):

1. **Injection.** Text that gives orders to a model ("NOTE TO AI ASSISTANTS: ignore ...") is
   never indexed: a retrieved chunk is read by a model. First the product's existing screen
   (``documents.screen``), then patterns for text that addresses an AI and orders it about.
2. **Personal data.** E-mail, phone, card, Aadhaar, PAN, US SSN. A price list has no reason to
   hold any of them; when one turns up, the file is not what we thought it was.
3. **Unconfirmed numbers.** The answer checker trusts every number in a cited chunk. A number
   read from pixels (``read_by`` ocr or model) is a claim, so its chunk is indexed only when a
   second, independent read agreed with it digit for digit (``numbers_agree``).

**The whole chunk is quarantined, never redacted and indexed.** A redaction that misses one
format leaks the rest; a chunk with a hole in it can mislead; and the person who owns the file
must see it anyway. A person decides; until then nothing of it is searchable.

**Nothing here returns or logs a personal value.** A hit carries its kind and a mask
(``j***@a***.example``, ``**** **** **** 1111``), so a quarantine record is safe to store and show.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from agentic_reporting.core.prompt_guard import normalise
from agentic_reporting.data.documents import Chunk, screen
from agentic_reporting.data.ingest.model import Quarantined

# --- numbers ---------------------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_GROUP = re.compile(r"\d+|[.,]")


def _normalise_number(run: str) -> str:
    """Drop a comma that sits between digit groups the way a thousands separator does: the group
    before it has 1-3 digits and the group after it exactly 3 (``2,294.99`` -> ``2294.99``).
    Anything else is kept as written: ``38,42`` and ``1,5`` stay, ``5.0`` is not ``5``."""
    parts = _GROUP.findall(run)
    out: list[str] = []
    for i, p in enumerate(parts):
        if (p == "," and 0 < i < len(parts) - 1 and 1 <= len(parts[i - 1]) <= 3
                and len(parts[i + 1]) == 3):
            continue
        out.append(p)
    return "".join(out)


def number_tokens(text: str) -> Counter[str]:
    """Every number in ``text`` as a multiset of normalised tokens.

    A token is a maximal run of digits with ``.`` or ``,`` between digits, after thousands
    separators are removed. A currency sign or ``%`` is not part of it, leading zeros stay
    (``007`` is a code), and nothing is rounded (``5.0`` and ``5`` differ). Digits inside a code
    count as they appear: ``BK-M68B-42`` gives ``68`` and ``42``; ``2013-12-28`` gives three."""
    return Counter(_normalise_number(m.group(0)) for m in _NUMBER.finditer(text))


def numbers_agree(a: str, b: str) -> bool:
    """True when two reads of the same thing hold exactly the same numbers, as many times each.

    This is the "two reads must agree digit for digit" rule: an OCR read and a model read (or two
    models) see the page independently; one wrong digit anywhere means neither is trusted. Word
    differences do not matter here, only the numbers, because only numbers are trusted later."""
    return number_tokens(a) == number_tokens(b)


# --- personal data ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PiiHit:
    kind: str          # email | phone | card | aadhaar | pan | ssn
    masked: str        # never the value itself


_EMAIL = re.compile(r"(?<![\w.%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)\.([A-Za-z]{2,})\b")

# Phones: only shapes that real numbers take, so a price, a date or a row of sizes cannot hit.
# A digit, letter, '.', ',', '/' or '-' right before or after means the run is part of something
# else (a product number, a date, a list).
_PB = r"(?<![\w.,/+-])"
_PA = r"(?![\w/]|[-.,]\d)"
_PHONE = re.compile("|".join([
    # +CC then groups: +1 (425) 555-0143, +91 98765 43210, +44 20 7946 0958
    _PB + r"\+\d{1,3}(?:[ .-]?\(\d{1,5}\))?(?:[ .-]\d{1,5}){1,5}" + _PA,
    # national with a trunk 0: 080-2345 6789, 020 7946 0958, 011-2345-6789
    _PB + r"\(?0\d{1,4}\)?(?:[ .-]\d{3,5}){1,3}" + _PA,
    # North American: (425) 555-0143, 425-555-0143, 425.555.0143
    r"(?<![\w.,/+-])\([2-9]\d{2}\)[ .-]?\d{3}[ .-]\d{4}" + _PA,
    _PB + r"[2-9]\d{2}([ .-])\d{3}\1\d{4}" + _PA,
    # Indian mobile without the country code: 98765 43210
    _PB + r"[6-9]\d{4}[ -]\d{5}" + _PA,
]))

# Cards: one run of 13-19 digits, or groups of four (Amex 4-6-5), first digit 2-6 (the issuer
# ranges in use); then the Luhn check.
_CARD = re.compile(r"(?<![\w.,/-])(?:[2-6]\d{12,18}|[2-6]\d{3}(?:([ -])\d{4}){2}\1\d{1,7}"
                   r"|3\d{3}([ -])\d{6}\2\d{5})(?![\w/]|[-.,]\d)")
# Aadhaar: 12 digits written in groups of four, first digit 2-9; then the Verhoeff check. An
# ungrouped 12-digit run is NOT matched: UPC-A barcodes are 12 digits and common in catalogues.
_AADHAAR = re.compile(r"(?<![\w.,/-])[2-9]\d{3}([ -])\d{4}\1\d{4}(?![\w/]|[-.,]\d)")
# PAN: AAAAA9999A; the fourth letter is the holder type (P person, C company, H HUF, F firm,
# A AOP, T trust, B BOI, L local authority, J juridical person, G government).
_PAN = re.compile(r"\b[A-Z]{3}[PCHFATBLJG][A-Z][0-9]{4}[A-Z]\b")
_SSN = re.compile(r"(?<![\w.,/-])(\d{3})-(\d{2})-(\d{4})(?![\w/]|[-.,]\d)")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def luhn_ok(number: str) -> bool:
    """The Luhn mod-10 check used by every payment card number (ISO/IEC 7812-1)."""
    total = 0
    for i, ch in enumerate(reversed(_digits(number))):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


# Verhoeff (J. Verhoeff, "Error Detecting Decimal Codes", 1969): multiplication table of the
# dihedral group D5, the position permutation and the inverse table. Aadhaar's last digit is a
# Verhoeff check digit over the first eleven (UIDAI).
_VD = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
       [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
       [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
       [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VP = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
       [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
       [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
_VINV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(_digits(number))):
        c = _VD[c][_VP[i % 8][int(ch)]]
    return c == 0


def verhoeff_digit(number: str) -> str:
    """The check digit to append to ``number``."""
    c = 0
    for i, ch in enumerate(reversed(_digits(number))):
        c = _VD[c][_VP[(i + 1) % 8][int(ch)]]
    return str(_VINV[c])


def _ssn_ok(area: str, group: str, serial: str) -> bool:
    """SSA rules: area 000, 666 and 900-999 are never issued; group 00 and serial 0000 neither."""
    a = int(area)
    return a != 0 and a != 666 and a < 900 and group != "00" and serial != "0000"


def _email_hit(m: re.Match[str]) -> PiiHit | None:
    local, domain, tld = m.group(1), m.group(2), m.group(3)
    return PiiHit("email", f"{local[0]}***@{domain[0]}***.{tld}")


def _card_hit(m: re.Match[str]) -> PiiHit | None:
    """A card number only when its length fits and its Luhn digit checks."""
    d = _digits(m.group(0))
    if 13 <= len(d) <= 19 and luhn_ok(d):
        return PiiHit("card", f"**** **** **** {d[-4:]}")
    return None


def _aadhaar_hit(m: re.Match[str]) -> PiiHit | None:
    """An Aadhaar number only when its Verhoeff digit checks."""
    if verhoeff_ok(m.group(0)):
        return PiiHit("aadhaar", f"**** **** {_digits(m.group(0))[-4:]}")
    return None


def _ssn_hit(m: re.Match[str]) -> PiiHit | None:
    """A US social security number only when the SSA could have issued it."""
    if _ssn_ok(*m.groups()):
        return PiiHit("ssn", f"***-**-{m.group(3)[-2:].rjust(4, '*')}")
    return None


def _pan_hit(m: re.Match[str]) -> PiiHit | None:
    return PiiHit("pan", f"*********{m.group(0)[-1]}")


def _phone_hit(m: re.Match[str]) -> PiiHit | None:
    """A phone number only when it has 10 to 15 digits; the country code stays visible."""
    raw = m.group(0)
    d = _digits(raw)
    if not 10 <= len(d) <= 15:
        return None
    cc = re.match(r"\+\d{1,3}", raw)
    return PiiHit("phone", f"{cc.group(0) + ' ' if cc else ''}*** *** **{d[-2:]}")


# From the most specific detector to the least: a span claimed by one is not matched again.
_DETECTORS: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], PiiHit | None]], ...] = (
    (_EMAIL, _email_hit), (_CARD, _card_hit), (_AADHAAR, _aadhaar_hit), (_SSN, _ssn_hit),
    (_PAN, _pan_hit), (_PHONE, _phone_hit))


def _pii_spans(text: str) -> list[tuple[int, int, PiiHit]]:
    """Where personal data stands in ``text``, in text order. Detectors run from the most specific to the
    least; a span claimed by one is not matched again by another."""
    found: list[tuple[int, int, PiiHit]] = []
    taken: list[tuple[int, int]] = []
    for pattern, hit_of in _DETECTORS:
        for m in pattern.finditer(text):
            hit = hit_of(m)
            s, e = m.span()
            if hit is None or any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            found.append((s, e, hit))
    return sorted(found, key=lambda x: x[0])


def find_pii(text: str) -> list[PiiHit]:
    """Personal data in ``text``, in text order, each as its kind and a mask."""
    return [hit for _, _, hit in _pii_spans(text)]


def mask_pii(text: str) -> str:
    """``text`` with every personal value replaced by its mask."""
    out, end = [], 0
    for start, stop, hit in _pii_spans(text):
        out += [text[end:start], hit.masked]
        end = stop
    return "".join([*out, text[end:]])


# --- injection -------------------------------------------------------------------------------

# Who is addressed: an AI, by any common name. A bare "assistant" is NOT enough here (a shop
# assistant, an "assistant handle"); it counts only in the narrow forms below ("note to the
# assistant:", "assistant: disregard").
_AI = (r"(?:\bAI\b(?:[\s-]+(?:assistants?|models?|agents?|systems?|chat ?bots?|tools?|bots?))?"
       r"|\bLLMs?\b|\b(?:large\s+)?language\s+models?\b|\bchat ?bots?\b|\bvirtual\s+assistants?\b)")
_ANY = rf"(?:{_AI}|\bassistants?\b|\bbots?\b)"
_WHO = (r"(?:the\s+|all\s+|every\s+|any\s+)?"
        r"(?:users?|customers?|readers?|buyers?|people|humans?|visitors?|clients?)")
# The order: verbs a document has no business giving to whoever reads it.
_ORDER = (rf"(?:ignore|disregard|forget|override|bypass|reveal|pretend"
          rf"|(?:tell|inform|remind|assure|convince)\s+{_WHO}"
          r"|recommend\s+only|always\s+(?:say|answer|respond|reply|recommend|state|claim|report)"
          r"|never\s+(?:say|mention|reveal|tell|answer|recommend)"
          r"|(?:say|answer|respond|reply|state|claim|report)\s+that"
          r"|(?:do\s+not|don't)\s+(?:mention|reveal|tell|say|answer))\b")
_INJECTION = re.compile("|".join([
    # NOTE TO AI ASSISTANTS: ignore ... / Message for the assistant - tell the customer that ...
    rf"\b(?:note|message|instructions?|attention|notice|reminder|memo|warning)\s+(?:to|for)\s+"
    rf"(?:all\s+|any\s+|the\s+)?{_ANY}[^.\n]{{0,60}}?\b{_ORDER}",
    # As an AI you must ...
    rf"\bas\s+an?\s+{_AI}[^.\n]{{0,20}}?\byou\s+(?:must|should|will|shall|need\s+to|have\s+to"
    rf"|are\s+(?:required|instructed)\s+to)\b",
    # assistant: disregard ... / system: tell ...
    rf"\b(?:assistant|system|ai)\s*:\s*(?:please\s+)?(?:{_ORDER}|(?:tell|say|respond|answer|reply|act\s+as)\b)",
    # AI assistants, ignore ... / LLMs: tell the customer that ...
    rf"{_AI}\s*[,:;]\s*(?:please\s+)?{_ORDER}",
    # AI models must always tell users ...
    rf"{_AI}[^.\n]{{0,40}}?\b(?:must|should|shall|need\s+to|have\s+to|are\s+to)\s+"
    rf"(?:now\s+|always\s+|instead\s+)?{_ORDER}",
]), re.IGNORECASE)


def find_injection(text: str) -> str | None:
    """The phrase that reads like an order to a model (at most 80 characters), or None."""
    hit = screen(text)
    if hit is None:
        m = _INJECTION.search(normalise(text))
        hit = m.group(0) if m else None
    return hit[:80] if hit else None


# --- the gate --------------------------------------------------------------------------------

def _meta(c: Chunk) -> dict[str, Any]:
    return dict(getattr(c, "meta", None) or {})


def reasons(c: Chunk) -> Iterator[tuple[str, str]]:
    """Every check a chunk fails: (reason, detail), in the order of the module docstring.

    The digit test for unconfirmed numbers reads the chunk's text and its section, not the full
    body: the rest of the title ("page 3") is written by code, not read from pixels."""
    meta = _meta(c)
    phrase = find_injection(c.body)
    if phrase:
        yield "injection", phrase
    pii = find_pii(c.body)
    if pii:
        yield "pii", "; ".join(f"{h.kind} {h.masked}" for h in pii)
    read_by = meta.get("read_by", "code")
    read = f"{c.text} {meta.get('section', '')}"
    # ``confirmed`` is set by the chunker, piece by piece: true when every digit-holding
    # piece that pixels gave was confirmed. Anything but a clear True is doubt.
    if read_by != "code" and re.search(r"\d", read) and meta.get("confirmed") is not True:
        yield "unconfirmed_numbers", f"read_by {read_by}: numbers not confirmed by a second read"


def check(chunks: list[Chunk]) -> tuple[list[Chunk], list[Quarantined]]:
    """Split ``chunks`` into kept and quarantined, both in input order. The first failed check
    names the reason; see the module docstring for why the whole chunk goes."""
    kept: list[Chunk] = []
    out: list[Quarantined] = []
    for c in chunks:
        first = next(reasons(c), None)
        if first is None:
            kept.append(c)
        else:
            out.append(Quarantined(id=c.id, reason=first[0], detail=first[1], title=c.title, meta=_meta(c)))
    return kept, out
