"""Does a document state a price or a sales number that disagrees with our data? (ADR-0048) Code only.

    clashes = find_clashes(chunks, load(db))          # [] = nothing disagrees

One clash holds the whole document for its owner. So the check is narrow on purpose: a false alarm stops
a good document, and people stop reading alarms that are often wrong. It speaks only when a statement
names ONE of our products or ONE period we fully cover, says plainly what the number is, and the number is
none of ours.

**What it reads:**

* table rows as the chunker writes them ("Number: BK-M68B-38; List price: 2,294.99."): list price, dealer
  price, standard cost, and sales by year, quarter or month;
* sentences: "The list price of the X is $5", "The X costs $5", "Internet sales in 2012 were $5.8 million".

**When it stays silent:** another currency in the same row or sentence, or in the heading of the table or
the section (not in the title of the whole document: that would switch the check off for every row), a sale,
a discount, an old price, "from" or "up to" a price, a target or a forecast, a period our data does not
cover from first to last day, a quarter or month with no year, a sales figure that may be a count (no dollar
sign and no cents), a number written another way ("2.294,99"), two products in one sentence, a product
called by one common word ("a chain"), or any wording it does not know. A price agrees when it is any price
we ever had for that product; rounding is accepted. So silence is not proof that a number is right.
"""

from __future__ import annotations

import re
from calendar import month_name
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.our_numbers import PRICE_COLUMNS, OurNumbers, plain

SHARE_APART = 0.005            # sales within half a percent agree (returns, a late booking, rounding)
SHARE_APART_ABOUT = 0.05       # "about $5.8 million"
SALES_CHANNELS = {"internet": ["internet"], "online": ["internet"], "web": ["internet"],
                  "reseller": ["reseller"], "dealer": ["reseller"]}
TITLE_CURRENCY = "the document's title names another currency ({}): its numbers may not be dollars"
SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9}

_FOREIGN = re.compile(r"[€£¥₹]|\b(?:EUR|GBP|JPY|INR|CHF|CAD|AUD|euros?|pounds? sterling|rupees?|yen)\b")
# A whole number as we write it: no digit goes on after it ("2.294,99" is no amount of ours).
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![.,]?\d)"
_CELL = re.compile(rf"(?P<dollar>\$)?\s?(?P<number>{_AMOUNT})")
_DOLLARS = re.compile(rf"\$\s?({_AMOUNT})|(?<![\d.,])({_AMOUNT})\s?(?:USD|(?:US )?dollars)\b", re.IGNORECASE)
_THOUSANDS_OR_CENTS = re.compile(r"[1-9]\d{0,2}\.\d{3}")      # "2.294" may be 2,294 in another country
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[\"'A-Z])")
# A row that ends with a number, and then a sentence of its own: "...; List price: 1.00. It ships free."
_ROW_THEN_SENTENCE = re.compile(rf"(?P<row>.*?: \$?\s?{_AMOUNT}\.)\s+(?P<rest>[\"'A-Z][^;]*)")
# Words that make a price another price than ours: an offer, the past, a range, a part of something.
_OTHER_PRICE = re.compile(
    r"%|\b(?:sale|discount\w*|offers?|promo\w*|off|save|saving\w*|special|clearance|now|was|were|old|former\w*"
    r"|previous\w*|until|from|up to|under|over|less|more|around|about|nearly|almost|per|each month|deposit"
    r"|used|second[- ]hand|shipping|delivery|fitting|repair|service|instead|plus|with|without|and|or|than"
    r"|competitor\w*|elsewhere|average)\b", re.IGNORECASE)
_PRICE_LABEL = re.compile(r"\b(list price|dealer price|standard cost)\b", re.IGNORECASE)
_PRICE_VERB = re.compile(r"\b(?:costs?|sells for|retails at|(?:is|are) priced at|price (?:is|of))\b",
                         re.IGNORECASE)
_MONTHS = [name.casefold() for name in month_name[1:]]
_PERIOD = (rf"(?:(?:{'|'.join(_MONTHS)}) 20\d\d|q[1-4] 20\d\d"
           r"|(?:the )?(?:first|second|third|fourth) quarter of 20\d\d|20\d\d-(?:0[1-9]|1[0-2])|20\d\d)")
_SALES_VERB = r"(?:were|was|came to|reached|totall?ed|amounted to|stood at)"
_OTHER_SALES = re.compile(r"\b(?:excluding|without|before|after|net of|including|except|forecast|plan\w*"
                          r"|target|budget|expected|tax|margin|profit)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Clash:
    chunk: str               # the chunk's id
    what: str                # "list price of BK-M68B-38"
    stated: str              # as the document writes it
    ours: list[str]          # what our data says
    note: str = ""           # what the owner should know before deciding

    def to_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if key != "note" or value}


# --- numbers -----------------------------------------------------------------------------------

def _number(text: str) -> float:
    return float(text.replace(",", ""))


def _half_step(text: str) -> float:
    """Half of the last digit written: "16.35" may stand for anything from 16.345 to 16.355."""
    decimals = len(text.partition(".")[2])
    return 0.5 * 10 ** -decimals


def _is_clear(text: str) -> bool:
    return not _THOUSANDS_OR_CENTS.fullmatch(text)


def _money(value: float) -> str:
    return f"{value:,.2f}"


def _price_agrees(stated: str, ours: set[float]) -> bool:
    room = max(_half_step(stated), 0.005) if "." in stated else 0.5
    return any(abs(_number(stated) - price) <= room + 1e-9 for price in ours)


# --- prices --------------------------------------------------------------------------------------

def cells(line: str) -> dict[str, str]:
    """One table row as the chunker writes it: column name -> cell. Empty when the line is not a row."""
    out: dict[str, str] = {}
    for part in line.strip().rstrip(".").split("; "):
        name, colon, value = part.partition(": ")
        if not colon:
            return {}
        out[plain(name)] = value.strip()
    return out


def _row_product(row: dict[str, str], ours: OurNumbers) -> str | None:
    """The product a row is about: its product number, else its exact name."""
    values = [plain(value) for value in row.values()]
    for value in values:
        if value in ours.numbers:
            return value
    named = plain(row.get("product") or row.get("product name") or row.get("name") or "")
    return named if named in ours.prices else None


def _row_prices(chunk: Chunk, row: dict[str, str], ours: OurNumbers) -> Iterator[Clash]:
    product = _row_product(row, ours)
    if product is None:
        return
    for kind in PRICE_COLUMNS:
        stated = _CELL.fullmatch(row.get(kind) or row.get(f"{kind} (usd)") or row.get(f"{kind} ($)") or "")
        known = ours.prices[product][kind]
        number = stated["number"] if stated else ""
        if known and number and _is_clear(number) and not _price_agrees(number, known):
            yield Clash(chunk.id, f"{kind} of {product.upper() if product in ours.numbers else product}",
                        number, [_money(price) for price in sorted(known)])


def _named_products(sentence: str, ours: OurNumbers) -> list[str]:
    """Our products named in a sentence, longest name first; a name inside a longer one does not count."""
    words = re.findall(r"[\w'/.-]*[\w'/]", plain(sentence).replace(",", ""))
    found: list[str] = []
    taken: set[int] = set()
    for size in range(min(8, len(words)), 0, -1):
        for start in range(len(words) - size + 1):
            span = set(range(start, start + size))
            name = ours.spoken.get(" ".join(words[start:start + size]))
            if name and not span & taken:
                found.append(name)
                taken |= span
    return found


def _is_plainly_ours(name: str, sentence: str, ours: OurNumbers) -> bool:
    """A product number, or a full product name of two words or more, written as we write it: "a chain" and
    "front brakes" are words of every bicycle shop."""
    if name in ours.numbers:
        return True
    written = ours.full_names.get(name, "")
    return " " in written and written in " ".join(sentence.replace(",", "").split())


def _sentence_price(chunk: Chunk, sentence: str, ours: OurNumbers) -> Iterator[Clash]:
    amounts = _DOLLARS.findall(sentence)
    label = _PRICE_LABEL.search(sentence)
    if len(amounts) != 1 or not (label or _PRICE_VERB.search(sentence)):
        return
    products = _named_products(sentence, ours)
    if len(products) != 1 or _OTHER_PRICE.search(plain(sentence).replace(products[0], "")):
        return
    if not _is_plainly_ours(products[0], sentence, ours):
        return
    kinds = [plain(label.group(1))] if label else ["list price", "dealer price"]
    known = {price for kind in kinds for price in ours.prices[products[0]][kind]}
    stated = next(part for part in amounts[0] if part)
    if known and _is_clear(stated) and not _price_agrees(stated, known):
        yield Clash(chunk.id, f"{' or '.join(kinds)} of {products[0]}", stated,
                    [_money(price) for price in sorted(known)][:6])


# --- sales ---------------------------------------------------------------------------------------

def period_of(text: str) -> tuple[date, date] | None:
    """First and last day of "2012", "March 2012", "Q1 2012", "2012-03" or "first quarter of 2012"."""
    words = plain(text).removeprefix("the ")
    if not re.fullmatch(_PERIOD, words):
        return None
    if re.fullmatch(r"20\d\d-\d\d", words):
        year, month, months = int(words[:4]), int(words[5:]), 1
    else:
        year = int(words[-4:])
        first = words.split()[0]
        quarters = {"q1": 1, "first": 1, "q2": 2, "second": 2, "q3": 3, "third": 3, "q4": 4, "fourth": 4}
        if first in _MONTHS:
            month, months = _MONTHS.index(first) + 1, 1
        elif first in quarters:
            month, months = 3 * quarters[first] - 2, 3
        else:
            month, months = 1, 12
    after = date(year + (month + months - 1) // 12, (month + months - 1) % 12 + 1, 1)
    return date(year, month, 1), after - timedelta(days=1)


def _our_sales(ours: OurNumbers, channel: str, period: tuple[date, date], place: str | None) -> list[float]:
    """Every figure that a sentence may mean; empty when our data cannot say. Plain "sales" may mean
    the internet, the resellers or both together."""
    names = SALES_CHANNELS.get(channel) or ["internet", "reseller"]
    where = {"country": ours.countries.get(place or ""), "category": ours.categories.get(place or "")}
    found = [ours.sales(name, *period, **where) for name in names]
    if any(value is None for value in found):
        return []
    figures = [value for value in found if value is not None]
    if len(figures) == 1:
        return figures
    return [sum(figures)] if channel in ("total", "overall", "company") else [*figures, sum(figures)]


def _sales_clash(chunk: Chunk, what: str, stated: tuple[str, str], figures: list[float],
                 share: float = SHARE_APART) -> Iterator[Clash]:
    """``stated``: the number and its scale word, as written."""
    number, scale = stated
    if not scale and not _is_clear(number):
        return
    size = SCALES.get(scale.lower(), 1.0)
    value, room = _number(number) * size, _half_step(number) * size
    if figures and not any(abs(value - ours) <= max(room, share * ours) for ours in figures):
        yield Clash(chunk.id, what, " ".join(stated).strip(), [_money(figure) for figure in figures])


def _sales_sentences(ours: OurNumbers) -> list[re.Pattern[str]]:
    places = "|".join(sorted(map(re.escape, [*ours.countries, *ours.categories]), key=len, reverse=True))
    who = (r"(?:our |the )?(?:(?P<channel>internet|online|web|reseller|dealer|total|overall|company) )?"
           rf"(?:sales|revenue|turnover)(?: (?:in|of|for) (?:the )?(?P<place>{places}))?")
    amount = (rf"(?P<about>about |around |approximately |roughly )?\$\s?(?P<number>{_AMOUNT})"
              r"(?:\s?(?P<scale>thousand|k|million|mn|m|billion|bn)\b)?(?:,.*)?")
    period = rf"(?:in|for|during) (?P<period>{_PERIOD})"
    return [re.compile(rf"{who} {period} {_SALES_VERB} {amount}", re.IGNORECASE),
            re.compile(rf"{period},? {who} {_SALES_VERB} {amount}", re.IGNORECASE)]


def _sentence_sales(chunk: Chunk, sentence: str, ours: OurNumbers,
                    patterns: list[re.Pattern[str]]) -> Iterator[Clash]:
    text = sentence.strip().rstrip(".!")
    if _OTHER_SALES.search(text):
        return
    found = next((m for m in (pattern.fullmatch(text) for pattern in patterns) if m), None)
    period = period_of(found["period"]) if found else None
    if not found or not period:
        return
    channel, place = plain(found["channel"] or ""), plain(found["place"] or "") or None
    what = f"{channel or 'any'} sales, {found['period']}{', ' + place if place else ''}"
    yield from _sales_clash(chunk, what, (found["number"], found["scale"] or ""),
                            _our_sales(ours, channel, period, place),
                            SHARE_APART_ABOUT if found["about"] else SHARE_APART)


def _row_period(cells: dict[str, str]) -> tuple[date, date] | None:
    """The period a row is about, from its year, quarter, month and period cells. None when it is not
    clear: a quarter with no year, a word we do not know, or two cells that do not fit together."""
    parts = {name: plain(value) for name, value in cells.items()}
    year = parts.pop("year", None)
    found = [period_of(year)] if year else []
    for name, value in parts.items():
        whole = period_of(value)
        if whole is None and year:
            numbered = {"quarter": f"q{value} {year}", "month": f"{year}-{value.zfill(2)}"}
            whole = period_of(f"{value} {year}") or period_of(numbered.get(name, ""))
        found.append(whole)
    periods = sorted((p for p in found if p), key=lambda p: p[1] - p[0])
    if not found or len(periods) != len(found):
        return None
    shortest = periods[0]
    return shortest if all(p[0] <= shortest[0] and shortest[1] <= p[1] for p in periods) else None


def _is_dollars(name: str, cell: re.Match[str]) -> bool:
    """A dollar sign, a column in dollars, or cents. "Sales: 3,397" may be pieces, "5.8" may be millions."""
    return bool(cell["dollar"]) or "(" in name or bool(re.search(r"\.\d\d$", cell["number"]))


def _row_sales(chunk: Chunk, row: dict[str, str], ours: OurNumbers) -> Iterator[Clash]:
    """A row of a sales table: a period, at most one country or category, and sales columns only."""
    when: dict[str, str] = {}
    place, columns = None, {}
    for name, value in row.items():
        sales = re.fullmatch(r"(?:(internet|online|reseller|total) )?sales(?: \((?:usd|\$)\))?", name)
        if sales and _CELL.fullmatch(value):
            columns[name] = sales.group(1) or ""
        elif name in ("year", "month", "quarter", "period"):
            when[name] = value
        elif name in ("country", "category") and place is None:
            place = plain(value)
        else:
            return
    period = _row_period(when)
    if period is None or (place and place not in {**ours.countries, **ours.categories}):
        return
    for name, channel in columns.items():
        cell = _CELL.fullmatch(row[name])
        if not _is_dollars(name, cell):
            continue
        stated = cell["number"]
        yield from _sales_clash(chunk, f"{name}, {period[0]} to {period[1]}{', ' + place if place else ''}",
                                (stated, ""), _our_sales(ours, channel, period, place))


# --- the document --------------------------------------------------------------------------------

def _headings(chunk: Chunk) -> tuple[str, str]:
    """The document's own title, and what this text stands under: its section and the name of its table.

    The section comes from the chunker's stamp, never from the written title ("<document>, page 3,
    <section>"): a document may be called "Prices, page 2, EUR". The first heading is mostly the document's
    title again, so it does not count as a section."""
    section = str(chunk.meta.get("section") or "")
    mark = f", page {chunk.meta.get('page')}" + (f", {section}" if section else "")
    document = chunk.title.rpartition(mark)[0] or chunk.title
    if " ".join(section.split()).startswith(document):
        section = section.partition(" > ")[2] if " > " not in document else ""
    first_line = chunk.text.partition("\n")[0]
    table = first_line if first_line.startswith(("Table: ", "Group: ")) else ""
    return document, f"{section} {table}"


def _row_and_sentences(line: str) -> tuple[str, list[str]]:
    """A line as one table row ("" when it is none) and the sentences before and after that row."""
    after = _SENTENCE.split(line)
    before: list[str] = []
    while len(after) > 1 and ": " not in after[0]:
        before.append(after.pop(0))
    row = " ".join(after)
    if not cells(row):
        return "", before + after
    cut = _ROW_THEN_SENTENCE.fullmatch(row)
    return (cut["row"], before + _SENTENCE.split(cut["rest"])) if cut else (row, before)


def find_clashes(chunks: list[Chunk], ours: OurNumbers) -> list[Clash]:
    """Every statement of the document that disagrees with our data, in reading order. A row or a sentence
    with another currency in it, or in the heading above it, is not compared."""
    patterns = _sales_sentences(ours)
    out: list[Clash] = []
    for chunk in chunks:
        document, heading = _headings(chunk)
        if _FOREIGN.search(heading):
            continue
        found: list[Clash] = []
        for line in chunk.text.split("\n"):
            row, sentences = _row_and_sentences(line)
            if row and not _FOREIGN.search(row):
                found += [*_row_prices(chunk, cells(row), ours), *_row_sales(chunk, cells(row), ours)]
            for sentence in sentences:
                if _FOREIGN.search(sentence):
                    continue
                found += _sentence_price(chunk, sentence, ours)
                found += _sentence_sales(chunk, sentence, ours, patterns)
        named = _FOREIGN.search(document)
        note = TITLE_CURRENCY.format(named.group(0)) if named else ""
        out += [replace(clash, note=note) for clash in found]
    return out
