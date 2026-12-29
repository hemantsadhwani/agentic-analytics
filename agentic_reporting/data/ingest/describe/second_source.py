"""The confirm rule: which parts of a page does a second source hold too?

A part is a heading, a paragraph or one table row. A part without any digit makes no
numeric claim and is confirmed. A part with a digit needs the second source, which is ONE
of:

* ``text``: the page's own text layer, the letters stored in a born-digital PDF. It is exact,
  and it is free. The part is confirmed when its words and whole numbers, in its own order,
  are found as ONE unbroken run in the text layer, in a place no other part has used. The
  rows of one table must be found in table order. A misread digit, a dropped decimal or
  minus sign, a number moved to another row and a misread word beside a number all break
  the run. A row with a number AND an empty cell is not confirmed: the layer has no columns,
  so it cannot say which column the number stands in. (A group row, one cell only, has no
  such doubt.) A bare number is looked for last, in what the labelled parts left over, and
  only as a whole line of the layer.
* ``second``: another read of the same pixels (a scanned page has no text layer). Both reads
  can be wrong, so the two must line up exactly: tables are paired in order, rows by
  position (or by a unique first cell when the row counts differ), and a row is confirmed
  when every CELL holds the same numbers as its twin, signs and decimals included. Headings
  and paragraphs are paired in order and must hold the same numbers. When the two reads do
  not line up (another number of tables, of paragraphs, of cells in a row), nothing with a
  number in the part that does not line up is confirmed: doubt goes to a person, never into
  the index.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from agentic_reporting.data.ingest.describe.same_numbers import (
    cell_key,
    cells_agree,
    has_numbers,
    has_odd_digits,
    is_number_token,
    same_numbers,
    words_and_numbers,
)
from agentic_reporting.data.ingest.model import Element


class TextLayer:
    """A page's own text as a run of tokens. A part is found when its tokens appear there as ONE
    unbroken run that no other part has used: every match takes its place in the layer, so one
    printed number cannot confirm two parts."""

    def __init__(self, text: str) -> None:
        self.tokens: list[str] = []
        self.line_starts: set[int] = set()
        self.line_ends: set[int] = set()
        for line in text.splitlines():
            found = words_and_numbers(line)
            if found:
                self.line_starts.add(len(self.tokens))
                self.tokens += found
                self.line_ends.add(len(self.tokens))
        self.used = [False] * len(self.tokens)
        self.at: dict[str, list[int]] = {}
        for i, t in enumerate(self.tokens):
            self.at.setdefault(t, []).append(i)

    def take(self, part: str, start: int = 0, *, whole_line: bool = False) -> int | None:
        """Find ``part`` at or after ``start``; mark it used; return where it ends, else None.
        ``whole_line``: the part must be a full line of the layer, nothing before or after."""
        want = words_and_numbers(part)
        if not want or has_odd_digits(part):
            return None
        n = len(want)
        for i in self.at.get(want[0], []):
            if i < start or self.tokens[i:i + n] != want or any(self.used[i:i + n]):
                continue
            if whole_line and not (i in self.line_starts and i + n in self.line_ends):
                continue
            self.used[i:i + n] = [True] * n
            return i + n
        return None


def _labelled(part: str) -> bool:
    """The part has a word beside its numbers. A bare number ("2025", a row that is only "38")
    has nothing to anchor it: it is looked for last, in what the labelled parts left, and it
    must be a whole line of the layer ("2025" is not confirmed by "valid to 2025")."""
    return any(not is_number_token(t) for t in words_and_numbers(part))


def _pair_rows(a: Element, b: Element) -> list[tuple[list[str], list[str] | None]]:
    """Each row of ``a`` with the row of ``b`` that should say the same, or None.

    Same row count: by position. Otherwise by the first cell (letters and digits only), and only
    when that cell is unique in both tables; a row with no clear partner gets None."""
    if len(a.rows) == len(b.rows):
        return list(zip(a.rows, b.rows, strict=True))
    firsts = Counter(cell_key(r[0]) for r in b.rows if r)
    mine = Counter(cell_key(r[0]) for r in a.rows if r)
    by_first = {cell_key(r[0]): r for r in b.rows if r and firsts[cell_key(r[0])] == 1}
    return [(r, by_first.get(cell_key(r[0])) if r and mine[cell_key(r[0])] == 1 else None) for r in a.rows]


def confirm(first: list[Element], second: list[Element] | None = None, *,
            text: str | None = None) -> tuple[list[Element], set[int]]:
    """Which parts of ``first`` (one page, as one reader gave it) does a second source confirm?

    Returns the page's elements and the indexes of the confirmed ones. A table whose rows are
    not all confirmed is SPLIT in two elements, confirmed rows first, so one bad digit
    quarantines one row, not the page. Pictures pass through untouched (a caption is stamped as
    a model's claim elsewhere). Against a second read only numbers are compared, not words.
    """
    if (second is None) == (text is None):
        raise ValueError("confirm needs exactly one second source: another read, or the text layer")
    verdicts = (_against_layer(first, TextLayer(text)) if text is not None
                else _against_read(first, second or []))
    out: list[Element] = []
    confirmed: set[int] = set()
    for e, verdict in zip(first, verdicts, strict=True):
        if e.kind == "figure":
            out.append(e)
            continue
        if e.kind != "table":
            out.append(e)
            if verdict:
                confirmed.add(len(out) - 1)
            continue
        good, bad = _split_rows(e, *verdict)
        if good or not bad:
            out.append(e.model_copy(update={"rows": good}))
            if verdict[0]:                         # the title and header are confirmed too
                confirmed.add(len(out) - 1)
        if bad:
            out.append(e.model_copy(update={"rows": bad, "continued": e.continued or bool(good)}))
    return out, confirmed


def _split_rows(table: Element, head_ok: bool, rows_ok: list[bool]
                ) -> tuple[list[list[str]], list[list[str]]]:
    """The table's confirmed rows, then the others. A doubtful title or header travels with every
    row that holds a number."""
    good: list[list[str]] = []
    bad: list[list[str]] = []
    for row, ok in zip(table.rows, rows_ok, strict=True):
        keep = ok and (head_ok or not has_numbers(" ".join(row)))
        (good if keep else bad).append(row)
    return good, bad


def row_text(row: list[str]) -> str:
    """A row as one line, its empty cells left out."""
    return " ".join(c for c in row if c.strip())


def _against_layer(first: list[Element], layer: TextLayer) -> list[Any]:
    """One verdict per element: a bool, or for a table ``(head_ok, [row_ok, ...])``.

    Two passes. Parts with a word beside their numbers take their place in the layer first, in
    page order; bare numbers come after and may use only what is left."""
    verdicts: list[Any] = [None] * len(first)
    later: list[tuple[int, int | None, str]] = []          # (element, row or None, part)
    for n, e in enumerate(first):
        if e.kind == "figure":
            continue
        if e.kind == "table":
            verdicts[n] = _table_against_layer(e, n, layer, later)
        else:
            verdicts[n] = _words_against_layer(e, n, layer, later)
    for n, i, part in later:
        ok = layer.take(part, whole_line=True) is not None
        if i is None:
            verdicts[n] = ok
        else:
            verdicts[n][1][i] = ok
    return verdicts


def _words_against_layer(e: Element, n: int, layer: TextLayer,
                         later: list[tuple[int, int | None, str]]) -> bool | None:
    """A heading's or paragraph's verdict; None when it is a bare number, left for ``later``."""
    if not has_numbers(e.text):
        return True
    if _labelled(e.text):
        return layer.take(e.text) is not None
    later.append((n, None, e.text))
    return None


def _table_against_layer(e: Element, n: int, layer: TextLayer,
                         later: list[tuple[int, int | None, str]]) -> tuple[bool, list[bool]]:
    """A table's verdict: its title and header, then each row in table order. A bare-number row
    is False for now and left for ``later``."""
    head = [h for h in [e.text, *e.header] if has_numbers(h)]
    head_ok = all(layer.take(h) is not None for h in head)
    rows_ok: list[bool] = []
    cursor = 0
    for i, row in enumerate(e.rows):
        part = row_text(row)
        filled = sum(1 for c in row if c.strip())
        if not has_numbers(part):
            rows_ok.append(True)
        elif filled > 1 and filled < len(row):
            rows_ok.append(False)                      # a number, and a column in doubt
        elif _labelled(part):
            end = layer.take(part, cursor)
            rows_ok.append(end is not None)
            cursor = end if end is not None else cursor
        else:
            rows_ok.append(False)
            later.append((n, i, part))
    return head_ok, rows_ok


def _against_read(first: list[Element], second: list[Element]) -> list[Any]:
    """One verdict per element, as ``_against_layer`` gives them, from another read of the page."""
    tables_a = [e for e in first if e.kind == "table"]
    tables_b = [e for e in second if e.kind == "table"]
    words_a = [e for e in first if e.kind not in ("table", "figure")]
    words_b = [e for e in second if e.kind not in ("table", "figure")]
    table_twin = (dict(zip(map(id, tables_a), tables_b, strict=True))
                  if len(tables_a) == len(tables_b) else {})
    word_twin = (dict(zip(map(id, words_a), words_b, strict=True))
                 if len(words_a) == len(words_b) else {})
    verdicts: list[Any] = []
    for e in first:
        if e.kind == "figure":
            verdicts.append(None)
            continue
        if e.kind != "table":
            twin = word_twin.get(id(e))
            verdicts.append(not has_numbers(e.text)
                            or (twin is not None and same_numbers(e.text, twin.text)))
            continue
        other = table_twin.get(id(e))
        head = [e.text, *e.header]
        head_ok = (not has_numbers(" ".join(head))
                   or (other is not None and cells_agree(head, [other.text, *other.header])))
        pairs = _pair_rows(e, other) if other is not None else [(r, None) for r in e.rows]
        verdicts.append((head_ok, [
            not has_numbers(" ".join(row))
            or (twin_row is not None and cells_agree(row, twin_row))
            for row, twin_row in pairs]))
    return verdicts
