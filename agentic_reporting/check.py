"""The deterministic number checker. No LLM, no network: regex + arithmetic.

Every number written in a section's text must match a fact (a numeric cell the section's
own query returned). Anything else is *unsupported* and never reaches the page.

Tolerance. A plain number must be within 0.5% of the fact (1e-9 absolute for zeros). A
percentage or a scaled number (``112k``, ``1.1 lakh``, ``twelve thousand``) is also allowed
to be the fact *rounded to the precision written*: ``-10%`` for -9.8, ``112k`` for 111,850.2.

What counts as a number (v2, 2026-11):

* ``-3.2``, ``+5``, ``1,234.5``, Indian grouping ``1,11,850.2``;
* percentages ``12%`` / ``12 percent`` (matched as 12 or 0.12, at the written precision);
* scaled numbers: glued ``112k``, ``1.2M``, ``3bn``, ``2cr``, or spaced ``0.11 million``,
  ``1.1 lakh``, ``2 crore``; lower-case ``m`` may mean million or minutes, both are tried;
* multipliers and units: ``3x``, ``250ms``, ``4GB`` are checked by their number;
* number words: ``one hundred and sixty``, ``twelve thousand``, ``twelve``, ``three times``.
  Only a bare ``one`` is skipped (``one of the regions``). Until 2026-11-15 words under
  twenty were skipped; a real-model run showed facts and a derived difference hiding there.

Direction words set the sign of an unsigned number: ``fell 9.8%`` / ``a 9.8% decline`` is
-9.8, ``rose 9.8%`` is +9.8, so ``up 9.8%`` against a fact of -9.8 fails. An explicit sign
wins. A level after ``to`` / ``from`` / ``at`` (``fell to 111,850``) keeps its own sign.

Ignored: dates (``2026-09``, ISO timestamps) and bare years that the query returned
(``dates_ok``); an impossible date (``2026-13``) is unsupported; list markers at the start of
a line; inline fact-key citations (``revenue[0]``); ordinals (``3rd``); identifiers (digits
glued to other letters: ``v007``, ``g3-v2``, ``73fc``).

Citations. ``check_section`` with ``numbers_used`` (the model's own claims) enforces them:
every number in the text must be cited by a fact key whose value it matches (else
*uncited*), and every citation must match its fact (else *bad citation*). Either fails the
section, so the graph sends it to repair. Citations decide which fact a number is
attributed to; the checker never trusts a citation it cannot verify.

Attribution hints (warnings, never failures): a number whose cited column is not named in
its sentence, or, for a multi-row result, whose row label (``North``, ``2026-08``) is not
named there. That is the "true number, wrong claim" case: a deterministic hint for the
human at the gate, not proof of meaning.

Known gaps, by design: words like ``twice``, ``half``, ``doubled``, ``a third``; derived
numbers (a difference the SQL did not return) are always unsupported.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

REL_TOL = 0.005
ABS_TOL = 1e-9

_NUM = r"(?:\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# Glued suffixes that make a token a checked number. Anything else glued = identifier.
SCALE = {"k": [1e3], "m": [1e6, 1.0], "mn": [1e6], "b": [1e9], "bn": [1e9],
         "cr": [1e7], "x": [1.0]}
UNITS = {"ms", "s", "sec", "secs", "h", "hr", "hrs", "min", "mins", "d", "gb", "mb", "tb",
         "kb", "km", "kg", "pp", "bps", "rpm", "rps", "qps"}
ORDINALS = {"st", "nd", "rd", "th"}
SCALE_WORDS = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "lakh": 1e5, "lakhs": 1e5,
               "lac": 1e5, "crore": 1e7, "crores": 1e7}

NUMBER_RE = re.compile(
    rf"(?<![\w.,\-+−])(?P<sign>[-+−])?(?P<num>{_NUM})(?![\d,]\d)"
    r"(?:(?P<pct>%)|\s+(?P<pctw>percent|per\s+cent)\b"
    rf"|\s+(?P<sw>{'|'.join(SCALE_WORDS)})\b|(?P<suf>[A-Za-z]+))?"
    r"(?![\w%])")
DATE_TOKEN_RE = re.compile(
    r"(?<![\w\-])(\d{4})-(\d{2})(?:-(\d{2}))?"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+\-]\d{2}:\d{2})?)?(?![\w\-])")
LIST_MARKER_RE = re.compile(r"(?m)^\s*\d{1,2}[.)](?=\s)")
CITATION_RE = re.compile(r"\w+\[\d+\]")

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
         "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
         "eighteen", "nineteen"]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
WORD_VALUE = {w: i for i, w in enumerate(_ONES)} | {w: 20 + 10 * i for i, w in enumerate(_TENS)}
_WORD = "|".join(sorted([*WORD_VALUE, "hundred", *SCALE_WORDS], key=len, reverse=True))
WORDS_RE = re.compile(
    rf"(?i)\b(?:{_WORD})(?:(?:\s+and\s+|[\s\-]+)(?:{_WORD}))*\b"
    r"(?P<tail>\s+(?:times|fold|percent|per\s+cent)\b|%)?")

DOWN = r"fell|fall|falls|falling|down|declin\w*|decreas\w*|drop\w*|lower|lost|shr[ai]nk\w*|" \
       r"contract\w*|dipp?\w*|slipp?\w*|reduc\w*|cut"
UP = r"rose|rise|rises|rising|up|increas\w*|grew|grow\w*|gain\w*|higher|climb\w*|jump\w*|" \
     r"improv\w*"
DIR_BEFORE_RE = re.compile(rf"(?i)\b(?:(?P<down>{DOWN})|(?P<up>{UP}))\b(?:\s+\w+){{0,2}}\s*$")
DIR_AFTER_RE = re.compile(   # noun forms only: "a 9.8% decline", never "111,850 down 9.8%"
    r"(?i)^\s*(?:(?P<down>declines?|decreases?|drops?|falls?|dips?|reductions?|contractions?)"
    r"|(?P<up>increases?|rises?|gains?|growth|jumps?|improvements?))\b")
DIRECTION_RE = re.compile(rf"(?i)\b(?:{DOWN}|{UP})\b")
# "fell to 111,850" is a level. "a decline of 9.8%" is a change, so "of" is NOT a level word
# (found by the first real-model run, 2026-11-15: DeepSeek wrote "a decrease of 9.8%").
LEVEL_BEFORE_RE = re.compile(r"(?i)\b(?:to|from|at)\s*$")
_MONTHS = ("jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
           "sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
# Natural-language dates: "September 29, 2026", "29 Sep 2026". Checked like ISO dates.
NATURAL_DATE_RE = re.compile(
    rf"(?i)\b(?:(?:{_MONTHS})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y1>\d{{4}})"
    rf"|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:{_MONTHS})\.?,?\s+(?P<y2>\d{{4}}))\b")
SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)")


@dataclass
class Hit:
    start: int
    end: int
    token: str
    fact_key: str | None      # None = unsupported
    cands: list[tuple[float, float]] = field(default_factory=list, repr=False)  # (value, tol)


@dataclass
class CheckResult:
    ok: bool
    unsupported: list[str] = field(default_factory=list)
    matched: dict[str, str] = field(default_factory=dict)      # token -> fact_key
    bad_citations: list[str] = field(default_factory=list)
    uncited: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    numbers_checked: int = 0

    def problems(self) -> list[str]:
        """What a repair prompt is told: every reason this section failed."""
        return ([*self.unsupported] + [f"{t} (not cited)" for t in self.uncited]
                + [f"citation {c} does not match its fact" for c in self.bad_citations])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------------ parsing

def _decimals(num: str) -> int:
    return len(num.split(".")[1]) if "." in num else 0


def parse_number(token: str) -> list[float]:
    """Candidate values for a plain or percent token: ``12.5%`` -> [12.5, 0.125]."""
    pct = token.endswith("%")
    v = float(token.rstrip("%").replace(",", "").replace("−", "-"))
    return [v, v / 100.0] if pct else [v]


def _candidates(m: re.Match[str], sign: float) -> list[tuple[float, float]] | None:
    """(value, absolute tolerance) pairs for a numeric match; None = not a checked number."""
    num = m.group("num")
    v = sign * float(num.replace(",", ""))
    half = 0.5 * 10 ** -_decimals(num)         # half a unit of the last written digit
    if m.group("pct") or m.group("pctw"):
        return [(v, half), (v / 100.0, half / 100.0)]
    if m.group("sw"):
        s = SCALE_WORDS[m.group("sw").lower()]
        return [(v * s, half * s)]
    suf = m.group("suf")
    if suf is None:
        return [(v, 0.0)]
    low = suf.lower()
    if low in ORDINALS and "." not in num:
        return None
    if low in SCALE:
        scales = SCALE[low] if suf != "M" else [1e6]
        return [(v * s, half * s if s != 1.0 else 0.0) for s in scales]
    if low in UNITS:
        return [(v, 0.0)]
    return None                                  # identifier such as 73fc


def words_value(phrase: str) -> tuple[float, float]:
    """``one hundred and sixty`` -> (160, 0); ``twelve thousand`` -> (12000, 500)."""
    parts = [p for p in re.split(r"[\s\-]+", phrase.lower()) if p and p != "and"]
    total, cur, last_scale = 0.0, 0.0, 0.0
    for p in parts:
        if p in WORD_VALUE:
            cur += WORD_VALUE[p]
            last_scale = 0.0
        elif p == "hundred":
            cur = (cur or 1) * 100
            last_scale = 100.0
        else:
            total += (cur or 1) * SCALE_WORDS[p]
            cur = 0.0
            last_scale = SCALE_WORDS[p]
    return total + cur, 0.5 * last_scale if last_scale >= 1000 else 0.0


def _sign_from_context(text: str, start: int, end: int, floor: int) -> float | None:
    before = text[max(floor, start - 40):start]
    if LEVEL_BEFORE_RE.search(before):
        return None
    m = DIR_BEFORE_RE.search(before) or DIR_AFTER_RE.match(text[end:end + 20])
    if not m:
        return None
    return -1.0 if m.group("down") else 1.0


MAX_ROUNDING = 0.05     # a written precision never buys more than 5% of the fact: "1k" != 699


def close(a: float, b: float, tol: float = 0.0) -> bool:
    """Within 0.5% (or ABS_TOL); or within the written precision ``tol``, capped at 5%."""
    tol = min(tol, MAX_ROUNDING * abs(b)) * (1 + 1e-9)      # 1e-9: float noise at the edge
    return abs(a - b) <= max(ABS_TOL, REL_TOL * abs(b), tol)


def matches(cands: list[tuple[float, float]], fact: float) -> bool:
    return any(close(v, float(fact), tol) for v, tol in cands)


def find_fact(cands: list[tuple[float, float]], facts: dict[str, Any],
              prefer: list[str] | None = None) -> str | None:
    for key in [*(prefer or []), *facts]:
        fv = facts.get(key)
        if isinstance(fv, (int, float)) and not isinstance(fv, bool) and matches(cands, fv):
            return key
    return None


def _mask(text: str, spans: list[tuple[int, int]]) -> str:
    chars = list(text)
    for s, e in spans:
        chars[s:e] = " " * (e - s)
    return "".join(chars)


def _valid_date(m: re.Match[str]) -> bool:
    month, day = int(m.group(2)), m.group(3)
    return 1 <= month <= 12 and (day is None or 1 <= int(day) <= 31)


# ------------------------------------------------------------------ scanning

def name_spans(text: str, names: list[str] | None) -> list[tuple[int, int]]:
    """Where a known name occurs ("Mountain-200 Black, 38"): its digits are part of the name.

    ``names`` must come from the data (text cells of the result, resolved filter values),
    never from the model, or a model could hide a number by calling it a name."""
    spans: list[tuple[int, int]] = []
    for n in sorted({x for x in names or [] if x and any(c.isdigit() for c in x)},
                    key=len, reverse=True):
        for m in re.finditer(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text, re.IGNORECASE):
            if not any(a <= m.start() < b for a, b in spans):
                spans.append(m.span())
    return spans


def _date_hits(text: str, ok_years: set[int], masked: list[tuple[int, int]]) -> list[Hit]:
    """Dates in ``text``: a date in a year the result does not hold, or not a real date, is a
    hit with no fact. Every date's span is added to ``masked``."""
    hits: list[Hit] = []
    for m in DATE_TOKEN_RE.finditer(text):
        masked.append(m.span())
        if int(m.group(1)) not in ok_years or not _valid_date(m):
            hits.append(Hit(m.start(), m.end(), m.group(0), None))
    for m in NATURAL_DATE_RE.finditer(text):
        masked.append(m.span())
        day, year = int(m.group("d1") or m.group("d2")), int(m.group("y1") or m.group("y2"))
        if year not in ok_years or not 1 <= day <= 31:
            hits.append(Hit(m.start(), m.end(), m.group(0), None))
    return hits


def _number_sign(m: re.Match[str], clean: str, prev_end: int) -> float:
    """The number's written sign, else the direction the words around it give, else +1."""
    sign_txt = m.group("sign")
    if sign_txt:
        return -1.0 if sign_txt in "-−" else 1.0
    return _sign_from_context(clean, m.start(), m.end(), prev_end) or 1.0


def _number_hits(clean: str, facts: dict[str, Any], ok_years: set[int],
                 prefer: list[str] | None) -> list[Hit]:
    """Every number written in digits (a year the result holds is not one), with its fact."""
    hits: list[Hit] = []
    prev_end = 0
    for m in NUMBER_RE.finditer(clean):
        tok = m.group(0)
        if re.fullmatch(r"\d{4}", tok) and int(tok) in ok_years:
            continue
        cands = _candidates(m, _number_sign(m, clean, prev_end))
        if cands is None:
            continue
        hits.append(Hit(m.start(), m.end(), tok, find_fact(cands, facts, prefer), cands))
        prev_end = m.end()
    return hits


def _word_hits(clean: str, facts: dict[str, Any], prefer: list[str] | None) -> list[Hit]:
    """Every number written in words, with its fact."""
    hits: list[Hit] = []
    for m in WORDS_RE.finditer(clean):
        phrase = m.group(0)[: m.start("tail") - m.start()] if m.group("tail") else m.group(0)
        v, tol = words_value(phrase)
        tail = (m.group("tail") or "").strip().lower()
        # Every number word is checked, except a bare "one" ("one of the regions", "no one").
        # Until 2026-11-15 words under twenty were skipped; the first real-model benchmark
        # showed models writing facts that way ("twelve incidents") and a derived difference
        # ("an increase of four incidents"), neither of which was being checked.
        if phrase.strip().lower() == "one" and not tail:
            continue
        sign = _sign_from_context(clean, m.start(), m.end(), 0) or 1.0
        v *= sign
        cands = [(v, tol)] + ([(v / 100.0, 0.0)] if tail in ("percent", "per cent", "%") else [])
        hits.append(Hit(m.start(), m.end(), m.group(0), find_fact(cands, facts, prefer), cands))
    return hits


def scan(text: str, facts: dict[str, Any], dates_ok: list[int] | None = None,
         prefer: list[str] | None = None, names: list[str] | None = None) -> list[Hit]:
    """Every checked number in ``text`` with its span and the fact it matched (or None)."""
    ok_years = set(dates_ok or [])
    masked: list[tuple[int, int]] = name_spans(text, names)
    text = _mask(text, masked)
    hits = _date_hits(text, ok_years, masked)
    masked += [m.span() for m in LIST_MARKER_RE.finditer(text)]
    masked += [m.span() for m in CITATION_RE.finditer(text)]
    clean = _mask(text, masked)
    hits += _number_hits(clean, facts, ok_years, prefer)
    numeric_spans = [m.span() for m in NUMBER_RE.finditer(clean)]
    clean = _mask(clean, numeric_spans)          # "1.1 lakh" is one number, not two
    hits += _word_hits(clean, facts, prefer)
    return sorted(hits, key=lambda h: h.start)


# ------------------------------------------------------------------ attribution hints

GENERIC = {"pct", "percent", "num", "count", "total", "avg", "sum", "value", "amt", "qty",
           "the", "per", "and", "mean", "median", "rate"}
CHANGE_WORDS = {"change", "delta", "growth", "diff"}


def row_labels(columns: list[str], rows: list[list[Any]]) -> dict[int, list[str]]:
    """Text cells per row (``North``, ``2026-08``), only when the result has several rows."""
    if len(rows) < 2:
        return {}
    return {i: [str(v) for v in r if isinstance(v, str) and v.strip()] for i, r in enumerate(rows)}


def _sentence(text: str, start: int) -> str:
    left = max((m.end() for m in SENTENCE_END_RE.finditer(text, 0, start)), default=0)
    m = SENTENCE_END_RE.search(text, start)
    return text[left:m.end() if m else len(text)]


def _names_column(col: str, sentence: str) -> bool:
    words = {w[:4] for w in re.findall(r"[a-z][a-z0-9]*", sentence.lower())}
    toks = [t for t in col.lower().split("_") if len(t) >= 3 and t not in GENERIC]
    if not toks:
        return True
    if any(t in CHANGE_WORDS for t in toks) and DIRECTION_RE.search(sentence):
        return True
    return any(t[:4] in words for t in toks)


def attribution_warnings(text: str, hits: list[Hit],
                         labels: dict[int, list[str]] | None = None) -> list[str]:
    out = []
    for h in hits:
        if not h.fact_key or "[" not in h.fact_key:
            continue
        col, _, idx = h.fact_key.partition("[")
        sent = _sentence(text, h.start)
        if not _names_column(col, sent):
            out.append(f"{h.token} is {h.fact_key}, but '{col}' is not named in its sentence")
        row = (labels or {}).get(int(idx.rstrip("]")))
        if row and not any(lab.lower() in sent.lower() for lab in row):
            out.append(f"{h.token} is {h.fact_key}, but its row ({', '.join(row)}) "
                       "is not named in its sentence")
    return out


# ------------------------------------------------------------------ the check

ROW_COUNT = "row_count"


def with_row_count(facts: dict[str, Any], n_rows: int) -> dict[str, Any]:
    """Add the number of rows the query returned as a fact ("the top five products" when
    five rows came back). Only for multi-row results; it never needs a citation."""
    return {**facts, ROW_COUNT: n_rows} if n_rows > 1 else facts


@dataclass(frozen=True)
class RowText:
    """Text the query's rows hold: each row's text cells (``row_labels``: a number is tied to
    its row by them) and the names that contain digits ("Mountain-200 Black, 38" is a name, not
    a number). Both come from the data, never from the model."""
    labels: dict[int, list[str]] | None = None
    names: list[str] | None = None


def check_section(text: str, facts: dict[str, Any], dates_ok: list[int] | None = None,
                  numbers_used: list[dict[str, Any]] | None = None,
                  row_text: RowText | None = None) -> CheckResult:
    """Check one section. ``numbers_used=None`` skips citation enforcement (unit use only);
    the graph always passes the model's list, so an empty list means "nothing cited"."""
    labels = row_text.labels if row_text else None
    names = row_text.names if row_text else None
    if labels:
        facts = with_row_count(facts, len(labels))
    bad, cited = [], []
    for ref in numbers_used or []:
        key, val = ref.get("fact_key"), ref.get("value")
        fv = facts.get(key) if isinstance(key, str) else None
        if fv is None or val is None or not close(float(val), float(fv)):
            bad.append(f"{key}={val}")
        else:
            cited.append(key)
    hits = scan(text, facts, dates_ok, prefer=cited, names=names)
    unsupported = [h.token for h in hits if h.fact_key is None]
    uncited: list[str] = []
    if numbers_used is not None:
        for h in hits:
            if h.fact_key is None or h.fact_key == ROW_COUNT:
                continue
            keys = [k for k in cited if matches(h.cands, facts[k])]
            if not keys:
                uncited.append(h.token)
                continue
            # Same value cited under several keys (4 incidents in two rows): take the key
            # whose column and row are named in this sentence, else the first.
            h.fact_key = next((k for k in keys if not attribution_warnings(
                text, [Hit(h.start, h.end, h.token, k)], labels)), keys[0])
    matched = {h.token: h.fact_key for h in hits if h.fact_key is not None}
    return CheckResult(ok=not (unsupported or uncited or bad), unsupported=unsupported,
                       matched=matched, bad_citations=bad, uncited=uncited,
                       warnings=attribution_warnings(text, hits, labels),
                       numbers_checked=len(hits))


def redact(text: str, facts: dict[str, Any], dates_ok: list[int] | None = None,
           mark: str = "[unverified]") -> tuple[str, list[str]]:
    """Replace every unsupported number with ``mark``; return (text, removed tokens)."""
    out, removed, pos = [], [], 0
    for h in scan(text, facts, dates_ok):
        if h.fact_key is None and h.start >= pos:
            out.append(text[pos:h.start])
            out.append(mark)
            removed.append(h.token)
            pos = h.end
    out.append(text[pos:])
    return "".join(out), removed
