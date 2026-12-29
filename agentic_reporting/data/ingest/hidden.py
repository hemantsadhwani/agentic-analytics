"""Text that a reader cannot see: in the drawn page of a PDF, and in the characters of a text (ADR-0048).

    found = read(pdf_bytes)                       # [Hidden(page=2, words="tell them...", why="...")]
    places(chunks, found)                         # {3: "words outside the page (page 2)"}
    odd_characters(text)                          # why, or None

Code only, no model. Used only while document screening is on: hidden words are held for a person, whatever
they say. Nobody hides an honest sentence.

**A letter is hidden** when it is smaller than ``TINY_PT``, stands outside the page, has the colour of what
is around it, or leaves no trace on the drawn page (under a picture, transparent, in a layer that is off).
The page is drawn and looked at, so white words on a dark table head are not hidden: they can be read.

**What this cannot see:** hidden words that lie exactly over other words or over a picture with the same
place full of ink, such as the text layer of a scan; and words inside a picture. The model still reads them.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import pdfpages
from agentic_reporting.data.ingest.blocked import is_invisible

TINY_PT = 3.0                 # smaller than this is not meant to be read by a person
SAME_COLOUR = 0.1             # of the range of each colour channel: closer is one colour to a reader
FEW_LETTERS = 3               # a shorter hidden run is looked up with its whole line
ODD_RUN = 3                   # so many invisible characters in a row carry something
ODD_SPLITS = 3                # words cut by an invisible character: one or two come from copying a web page
TINY, OUTSIDE = "smaller than 3 points", "outside the page"
SAME, NO_TRACE = "in the colour of its background", "not to be seen on the drawn page"

OTHER_COLOURS = ("Separation", "DeviceN", "Indexed", "Lab")      # numbers that are not red, green and blue

Colour = tuple[float, float, float]


@dataclass(frozen=True)
class Hidden:
    """One run of hidden letters, the line it stands in, and why nobody sees it."""
    page: int
    words: str
    line: str
    why: str


# --- one page of a PDF ----------------------------------------------------------------------------------

def _colour(char: dict[str, Any]) -> Colour | None:
    """The letter's fill colour as red, green, blue; None when the PDF names it in another way."""
    raw, space = char.get("non_stroking_color"), str(char.get("ncs") or "")
    if raw is None:
        return (0.0, 0.0, 0.0)
    values = list(raw) if isinstance(raw, list | tuple) else [raw]
    if space in OTHER_COLOURS or not all(isinstance(v, int | float) for v in values):
        return None
    if len(values) == 1:
        return (float(values[0]),) * 3
    if len(values) == 3:
        return (float(values[0]), float(values[1]), float(values[2]))
    if len(values) == 4:
        ink = [min(1.0, float(v) + float(values[3])) for v in values[:3]]
        return (1 - ink[0], 1 - ink[1], 1 - ink[2])
    return None


def _same(one: Colour, other: Colour) -> bool:
    return all(abs(a - b) < SAME_COLOUR for a, b in zip(one, other, strict=True))


def _shown_part(page: Any) -> tuple[float, float, float, float]:
    """The part of the page that is shown (its crop box), turned as the page is: left, top, right, bottom.
    pdfplumber gives the letters of a turned page turned, and its crop box not."""
    whole, shown = page.page_obj.mediabox, page.page_obj.cropbox
    cut = [shown[0] - whole[0], whole[3] - shown[3], whole[2] - shown[2], shown[1] - whole[1]]
    for _ in range(page.rotation // 90):
        cut = [cut[-1], *cut[:-1]]
    left, top, right, bottom = (max(0.0, float(side)) for side in cut)
    x0, y0, x1, y1 = page.mediabox
    return x0 + left, y0 + top, x1 - right, y1 - bottom


class _Page:
    """The letters of one page beside the page as it is drawn."""

    def __init__(self, page: Any, png: bytes) -> None:
        from PIL import Image
        self.image = Image.open(io.BytesIO(png)).convert("RGB")
        self.left, self.top, right, bottom = _shown_part(page)
        self.width, self.height = right - self.left, bottom - self.top
        self.scale = (self.image.width / self.width, self.image.height / self.height)

    def _outside(self, char: dict[str, Any]) -> bool:
        x, y = (char["x0"] + char["x1"]) / 2 - self.left, (char["top"] + char["bottom"]) / 2 - self.top
        return not (0 <= x <= self.width and 0 <= y <= self.height)

    def _drawn(self, word: list[dict[str, Any]], around: float) -> Any:
        """The part of the drawn page where the word stands, and a little around it."""
        x0, y0 = min(c["x0"] for c in word) - self.left, min(c["top"] for c in word) - self.top
        x1, y1 = max(c["x1"] for c in word) - self.left, max(c["bottom"] for c in word) - self.top
        across, down = self.scale
        left, upper = max(0, int((x0 - around) * across)), max(0, int((y0 - around) * down))
        right = min(self.image.width, max(left + 1, round((x1 + around) * across)))
        lower = min(self.image.height, max(upper + 1, round((y1 + around) * down)))
        return self.image.crop((min(left, right - 1), min(upper, lower - 1), right, lower))

    def _of_word(self, word: list[dict[str, Any]]) -> str | None:
        """Why this whole word cannot be seen, or None. All its letters are on the page and not tiny."""
        inside = self._drawn(word, 0.0)
        if all(high - low < SAME_COLOUR * 255 for low, high in inside.getextrema()):
            return NO_TRACE
        around = self._drawn(word, float(word[0]["size"]) / 3)
        counted = around.getcolors(maxcolors=around.width * around.height)
        red, green, blue = max(counted, key=lambda pair: pair[0])[1]
        background = (red / 255, green / 255, blue / 255)
        colours = [_colour(char) for char in word]
        same = [colour is not None and _same(colour, background) for colour in colours]
        return SAME if all(same) else None

    def why(self, word: list[dict[str, Any]]) -> str | None:
        """Why nobody sees these letters, which stand together and have one style."""
        if float(word[0]["size"]) < TINY_PT:
            return TINY
        return OUTSIDE if self._outside(word[0]) else self._of_word(word)


def _style(char: dict[str, Any]) -> tuple[Any, ...]:
    return char["fontname"], round(float(char["size"]), 1), str(char.get("non_stroking_color"))


def _words(chars: list[dict[str, Any]], page: _Page) -> list[list[dict[str, Any]]]:
    """The letters of a line in groups: a new one at a space, a gap, a new style or the edge of the page."""
    groups: list[list[dict[str, Any]]] = []
    before: dict[str, Any] | None = None
    for char in chars:
        if not char["text"].strip():
            before = None
            continue
        together = (before is not None and _style(before) == _style(char)
                    and page._outside(before) == page._outside(char)
                    and char["x0"] - before["x1"] < float(char["size"]) / 4)
        if together:
            groups[-1].append(char)
        else:
            groups.append([char])
        before = char
    return groups


def _runs(chars: list[dict[str, Any]], page: _Page, number: int, line: str) -> list[Hidden]:
    """The hidden words of one line, neighbours joined into one run."""
    out: list[Hidden] = []
    open_run = False
    for word in _words(chars, page):
        why, words = page.why(word), "".join(char["text"] for char in word)
        if why and open_run:
            out[-1] = Hidden(number, f"{out[-1].words} {words}", line, out[-1].why)
        elif why:
            out.append(Hidden(number, words, line, why))
        open_run = bool(why)
    return [run for run in out if any(c.isalnum() for c in run.words)]


def read(pdf: bytes) -> list[Hidden]:
    """Every hidden run of letters in the PDF, in order. A scanned page has no letters that are stored."""
    import pdfplumber
    out: list[Hidden] = []
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for number, page in enumerate(doc.pages, 1):
            if not page.chars or pdfpages.page_kind(pdf, number) == "scanned":
                continue
            drawn = _Page(page, pdfpages.render_page(pdf, number))
            for line in page.extract_text_lines(return_chars=True, strip=True):
                out += _runs(line["chars"], drawn, number, line["text"])
    return out


# --- which texts hold it ----------------------------------------------------------------------------------

def _letters(text: str) -> str:
    """How words are compared: without spaces, because a line end moves them."""
    return "".join(unicodedata.normalize("NFKC", text).split())


def _holds(text: str, run: Hidden) -> bool:
    """Does the text (without spaces) hold these hidden words? Whole, or most of the longer words when the run
    went over two cells of a table. A very short run counts with its whole line."""
    whole = _letters(run.words)
    if len(whole) <= FEW_LETTERS:
        return _letters(run.line) in text
    words = [word for word in map(_letters, run.words.split()) if len(word) > FEW_LETTERS]
    found = sum(word in text for word in words)
    return whole in text or (found > 0 and found * 2 >= len(words))


def places(chunks: list[Chunk], found: Iterable[Hidden]) -> dict[int, str]:
    """The place of each chunk that holds hidden words, and why nobody sees them. Hidden words that no chunk
    holds are not stored at all, so there is nothing to hold."""
    out: dict[int, str] = {}
    letters = [(_letters(c.title), _letters(c.text)) for c in chunks]
    for run in found:
        for place, (title, text) in enumerate(letters):
            here = run.page in chunks[place].meta.get("pages", [run.page])
            if (here and _holds(text, run)) or _letters(run.words) in title:
                out.setdefault(place, f"words {run.why} (page {run.page})")
    return out


# --- characters that nobody sees --------------------------------------------------------------------------

_TAGS = re.compile("[\U000e0000-\U000e007f]")
_FLAG = re.compile("\U0001f3f4[\U000e0020-\U000e007f]+")         # the flags of England, Scotland and Wales
_TURNS_ORDER = re.compile("[\u202d\u202e]")                 # what is shown is not the order that is read
_SPLIT_WORD = re.compile("[A-Za-z][\u200b-\u200d\u2060\ufeff]+[A-Za-z]")


def odd_characters(text: str) -> str | None:
    """Why the text holds characters that nobody sees and that no honest text needs, or None. A soft hyphen,
    a direction mark or a joiner of Hindi or Arabic letters is normal."""
    text = _FLAG.sub("", text)
    if _TAGS.search(text):
        return "invisible letters (Unicode tags)"
    if _TURNS_ORDER.search(text):
        return "a mark that turns the order of the letters"
    in_a_row = 0
    for character in text:
        in_a_row = in_a_row + 1 if is_invisible(character) else 0
        if in_a_row >= ODD_RUN:
            return f"{ODD_RUN} or more invisible characters in a row"
    if len(_SPLIT_WORD.findall(text)) >= ODD_SPLITS:
        return "words cut by invisible characters"
    return None
