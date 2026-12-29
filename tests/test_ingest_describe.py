"""ingest.describe: captions, page reads and the confirm rule. Offline: fake vision, a folder cache.

The confirm tests are written as an adversary: the question each one asks is "can a WRONG number
end up confirmed?". Holes found in two attacks (16 Dec 2026) are kept here as ordinary tests. Tests
named ``..._recall_cost`` pin a RIGHT number the strict rule refuses: safe, but it costs recall.
"""

from __future__ import annotations

import io
import json
import random
import string
from collections.abc import Callable

import pytest

# Pages and pictures are rendered with pdfium and Pillow (the [ingest] extra). The test job does
# not install them; the ingest job does, and runs this file in full.
pytest.importorskip("pypdfium2")
pytest.importorskip("PIL")

from agentic_reporting.core.blobs import LocalBlobs  # noqa: E402
from agentic_reporting.core.providers import pricing  # noqa: E402
from agentic_reporting.data.ingest import describe as d  # noqa: E402
from agentic_reporting.data.ingest.model import Element, Page, ParsedDoc, ParseResult, sha256  # noqa: E402
from agentic_reporting.data.ingest.pdfpages import PAGE_RENDER_SCALE, render_page  # noqa: E402

# --- element builders ----------------------------------------------------------------------


def head(text: str, level: int = 1) -> Element:
    return Element(kind="heading", page=1, text=text, level=level, read_by="model")


def para(text: str) -> Element:
    return Element(kind="text", page=1, text=text, read_by="model")


def table(*rows: list[str], header: tuple[str, ...] = ("Item", "Price"), title: str = "",
          continued: bool = False) -> Element:
    return Element(kind="table", page=1, text=title, header=list(header), rows=[list(r) for r in rows],
                   continued=continued, read_by="model")


def fig(image: str = "f" * 64, text: str = "") -> Element:
    return Element(kind="figure", page=1, image=image, text=text)


def confirmed_rows(out: list[Element], ok: set[int]) -> list[list[str]]:
    return [r for i in sorted(ok) if out[i].kind == "table" for r in out[i].rows]


def unconfirmed_rows(out: list[Element], ok: set[int]) -> list[list[str]]:
    return [r for i, e in enumerate(out) if e.kind == "table" and i not in ok for r in e.rows]


def row_ok(row: list[str], layer: str, header: tuple[str, ...] = ("Item", "Price")) -> bool:
    """Is this one row confirmed by the text layer?"""
    out, ok = d.confirm([table(row, header=header)], text=layer)
    return confirmed_rows(out, ok) == [row]


# --- confirm: the arguments ----------------------------------------------------------------


def test_confirm_refuses_two_second_sources():
    with pytest.raises(ValueError):
        d.confirm([para("a 1")], [para("a 1")], text="a 1")


def test_confirm_refuses_no_second_source():
    with pytest.raises(ValueError):
        d.confirm([para("a 1")])


def test_confirm_of_empty_first_is_empty_in_both_modes():
    assert d.confirm([], text="Bike 15") == ([], set())
    assert d.confirm([], [para("Bike 15")]) == ([], set())


# --- confirm against the text layer --------------------------------------------------------


def test_text_layer_holding_every_row_confirms_the_table_whole():
    t = table(["Bike", "15"], ["Helmet", "18"])
    out, ok = d.confirm([t], text="Item Price\nBike 15\nHelmet 18")
    assert out == [t]
    assert ok == {0}


def test_text_layer_splits_a_table_at_a_wrong_digit():
    t = table(["Bike", "12%"], ["Helmet", "18%"], ["Lamp", "20%"])
    out, ok = d.confirm([t], text="Bike 12% Helmet 15% Lamp 20%")
    assert [e.rows for e in out] == [[["Bike", "12%"], ["Lamp", "20%"]], [["Helmet", "18%"]]]
    assert [e.continued for e in out] == [False, True]
    assert ok == {0}


def test_text_layer_number_printed_once_confirms_only_the_row_it_belongs_to():
    t = table(["Bike", "15"], ["Helmet", "15"], ["Lamp", "20"])
    out, ok = d.confirm([t], text="Bike 15 Helmet 18 Lamp 20")
    assert confirmed_rows(out, ok) == [["Bike", "15"], ["Lamp", "20"]]
    assert unconfirmed_rows(out, ok) == [["Helmet", "15"]]


def test_text_layer_number_moved_to_another_row_is_not_confirmed():
    t = table(["Bike", "18"], ["Helmet", "15"])
    out, ok = d.confirm([t], text="Item Price\nBike 15\nHelmet 18")
    assert confirmed_rows(out, ok) == []


def test_text_layer_misread_word_beside_a_number_breaks_the_run():
    assert not row_ok(["Bke", "15"], "Bike 15")


def test_text_layer_rows_without_numbers_are_confirmed():
    t = table(["Accessories", ""], ["Helmet", "19"])
    out, ok = d.confirm([t], text="Accessories Helmet 18")
    assert confirmed_rows(out, ok) == [["Accessories", ""]]
    assert unconfirmed_rows(out, ok) == [["Helmet", "19"]]


def test_text_layer_headings_and_paragraphs():
    first = [head("Prices 2024"), para("Bike costs 15."), para("Helmet costs 19."), para("No numbers here.")]
    out, ok = d.confirm(first, text="Prices 2024 Bike costs 15. Helmet costs 18.")
    assert out == first
    assert ok == {0, 1, 3}


def test_text_layer_heading_with_a_misread_year_is_not_confirmed():
    _, ok = d.confirm([head("Price list 2025")], text="Price list 2024\nBike 15")
    assert ok == set()


def test_text_layer_number_is_a_whole_token_not_part_of_a_longer_number():
    assert not row_ok(["Bike", "15"], "Bike 150\nBike 115\nBike 1,15\nBike 315")


def test_text_layer_number_beside_an_empty_cell_is_refused():
    # The layer has no columns: with a cell empty it cannot say which column 15 stands in.
    header = ("Item", "List", "Dealer")
    assert not row_ok(["Bike", "15", ""], "Item List Dealer\nBike 15", header)
    assert not row_ok(["Bike", "", "", "15"], "Bike 15", ("Item", "A", "B", "C"))
    assert row_ok(["Mountain-200", "", ""], "Item List Dealer\nMountain-200", header)   # a group row


def test_text_layer_cells_listed_in_another_order_is_unconfirmed_recall_cost():
    # Strict and safe: a layer that stores a table column by column holds the right numbers in
    # another order, so no row of it is confirmed.
    assert not row_ok(["Bike", "15"], "Item\nBike\nHelmet\nPrice\n15\n18")


def test_text_layer_thousands_separator_written_differently_is_the_same_number():
    # A regular thousands comma is dropped on both sides; an irregular one is kept as printed.
    assert row_ok(["Bike", "2,294.99"], "Bike 2294.99")
    assert row_ok(["Bike", "2294.99"], "Bike 2,294.99")
    assert row_ok(["Bike", "2,294.99"], "Bike 2,294.99")
    assert not row_ok(["Bike", "22,94.99"], "Bike 2,294.99")


def test_text_layer_non_breaking_space_is_a_space():
    assert row_ok(["Bike", "15"], "Item Price\nBike 15")
    assert row_ok(["Bike", "2 294"], "Bike 2 294")


def test_text_layer_fullwidth_digits_in_the_layer_are_folded():
    assert row_ok(["Bike", "15"], "Bike １５")              # fullwidth 15 is 15
    assert not row_ok(["Bike", "15"], "Bike １８")
    assert not row_ok(["Bike", "١٥"], "Bike ١٥")              # a script we do not read: refused


def test_text_layer_hyphenated_line_break_is_refused_recall_cost():
    assert not row_ok(["Helmet", "18"], "Hel-\nmet 18")


def test_text_layer_suspect_title_confirms_no_row_with_a_number():
    t = table(["Road", ""], ["Bike", "15"], ["Helmet", "18"], title="Prices 2025")
    out, ok = d.confirm([t], text="Prices 2024 Road Bike 15 Helmet 18")
    assert confirmed_rows(out, ok) == []           # the suspect title travels with every part
    assert [e.rows for e in out] == [[["Road", ""]], [["Bike", "15"], ["Helmet", "18"]]]


def test_text_layer_suspect_header_confirms_no_row_with_a_number():
    t = table(["Bike", "15"], header=("Item", "Price 2025"))
    out, ok = d.confirm([t], text="Item Price 2024 Bike 15")
    assert confirmed_rows(out, ok) == []


def test_text_layer_row_across_two_layer_rows_needs_its_label_in_place():
    # A labelled row can only match where its label sits right before its numbers, so a run
    # built from the end of one layer row and the start of the next is not a realistic misread.
    layer = "I A B\nBike 15 20\nHelmet 18 22"
    assert not row_ok(["Helmet", "20", "18"], layer, ("I", "A", "B"))
    assert row_ok(["Helmet", "18", "22"], layer, ("I", "A", "B"))


# --- text layer: holes found in the second attack, now closed -----------------------------------------------


def test_text_layer_dropped_decimals_are_not_confirmed():
    assert not row_ok(["Bike", "15"], "Item Price\nBike 15.75\nHelmet 18")
    assert not row_ok(["Bike", "2,294"], "Item Price\nBike 2,294.99")


def test_text_layer_number_punctuation_counts():
    assert not row_ok(["Bike", "1.500"], "Item Price\nBike 1,500")
    assert not row_ok(["Bike", "123 45"], "Item Price\nBike 123.45")


def test_text_layer_dropped_minus_sign_is_not_confirmed():
    assert not row_ok(["Margin", "3.2%"], "Item Price\nMargin -3.2%")


def test_text_layer_unicode_digits_in_the_read_are_not_confirmed():
    assert not row_ok(["Bike", "１８"], "Item Price\nBike 15")      # fullwidth 18
    _, ok = d.confirm([head("Prices ２０２５")], text="Prices 2024")
    assert ok == set()


def test_text_layer_number_in_the_wrong_column_is_not_confirmed():
    # The page: Bike has a list price of 15 and no dealer price. The read puts 15 under Dealer.
    assert not row_ok(["Bike", "", "15"], "Item List Dealer\nBike 15", ("Item", "List", "Dealer"))


def test_text_layer_label_less_number_part_is_not_confirmed_elsewhere():
    header = ("Item", "A", "B")
    t = table(["Bike", "15", "38"], ["Helmet", "18", "22"], ["", "", "38"], header=header)
    out, ok = d.confirm([t], text="Item A B\nBike 15 38\nHelmet 18 22\n60")      # total is 60
    assert ["", "", "38"] not in confirmed_rows(out, ok)
    _, ok = d.confirm([head("2025")], text="Prices 2024 valid to 2025")
    assert ok == set()


# --- confirm against a second read ---------------------------------------------------------


def page_a() -> list[Element]:
    return [head("Price list"), para("Valid from 1 May."),
            table(["Bike", "15"], ["Helmet", "18"], ["Lamp", "20"])]


def test_two_identical_reads_confirm_everything():
    out, ok = d.confirm(page_a(), page_a())
    assert out == page_a()
    assert ok == {0, 1, 2}


def test_one_differing_digit_unconfirms_only_that_row():
    first = page_a()
    first[2].rows[1] = ["Helmet", "19"]
    out, ok = d.confirm(first, page_a())
    assert confirmed_rows(out, ok) == [["Bike", "15"], ["Lamp", "20"]]
    assert unconfirmed_rows(out, ok) == [["Helmet", "19"]]
    assert ok == {0, 1, 2}


def test_numbers_swapped_between_rows_unconfirm_both_rows():
    first = page_a()
    first[2].rows[0], first[2].rows[1] = ["Bike", "18"], ["Helmet", "15"]
    out, ok = d.confirm(first, page_a())
    assert confirmed_rows(out, ok) == [["Lamp", "20"]]
    assert unconfirmed_rows(out, ok) == [["Bike", "18"], ["Helmet", "15"]]


def test_numbers_swapped_between_cells_of_one_row_are_not_confirmed():
    header = ("Item", "List price", "Dealer price")
    first = [table(["Bike", "18", "15"], header=header)]
    second = [table(["Bike", "15", "18"], header=header)]
    out, ok = d.confirm(first, second)
    assert confirmed_rows(out, ok) == []


def test_rows_with_different_cell_counts_are_not_confirmed():
    out, ok = d.confirm([table(["Bike", "15", ""])], [table(["Bike", "15"])])
    assert confirmed_rows(out, ok) == []


def test_header_numbers_compared_cell_by_cell():
    first = [table(["Bike", "15", "18"], header=("Item", "2024", "2025"))]
    second = [table(["Bike", "15", "18"], header=("Item", "2025", "2024"))]
    out, ok = d.confirm(first, second)
    assert confirmed_rows(out, ok) == []


def test_row_missing_from_second_read_pairs_the_rest_by_first_cell():
    first = [table(["Bike", "15"], ["Helmet", "18"], ["Lamp", "20"])]
    second = [table(["Bike", "15"], ["Lamp", "20"])]
    out, ok = d.confirm(first, second)
    assert confirmed_rows(out, ok) == [["Bike", "15"], ["Lamp", "20"]]
    assert unconfirmed_rows(out, ok) == [["Helmet", "18"]]


def test_duplicate_first_cell_has_no_partner():
    first = [table(["Bike", "15"], ["Bike", "16"], ["Lamp", "20"])]
    second = [table(["Bike", "15"], ["Bike", "16"], ["Lamp", "20"], ["Bell", "4"])]
    out, ok = d.confirm(first, second)
    assert confirmed_rows(out, ok) == [["Lamp", "20"]]
    assert unconfirmed_rows(out, ok) == [["Bike", "15"], ["Bike", "16"]]


def test_first_cell_pairing_ignores_case_and_punctuation():
    first = [table(["Road-Bike", "15"], ["Lamp", "20"], ["Bell", "4"])]
    second = [table(["road bike", "15"], ["Lamp", "20"])]
    out, ok = d.confirm(first, second)
    assert ["Road-Bike", "15"] in confirmed_rows(out, ok)
    assert unconfirmed_rows(out, ok) == [["Bell", "4"]]


def test_different_table_counts_confirm_no_row_with_a_number():
    first = [table(["Road", ""], ["Bike", "15"], title="Price list")]
    second = [table(["Road", ""], ["Bike", "15"], title="Price list"), table(["Bell", "4"])]
    out, ok = d.confirm(first, second)
    assert confirmed_rows(out, ok) == [["Road", ""]]
    assert unconfirmed_rows(out, ok) == [["Bike", "15"]]


def test_a_number_only_the_second_read_holds_unconfirms_only_its_twin():
    first = [para("Bike 15"), para("Helmet 18"), table(["Lamp", "15"]), para("Total")]
    second = [para("Bike 15"), para("Helmet 18 or 15"), table(["Lamp", "15"]), para("Total 15")]
    out, ok = d.confirm(first, second)
    assert ok == {0, 2, 3}             # "Total" makes no numeric claim of its own
    assert confirmed_rows(out, ok) == [["Lamp", "15"]]


def test_suspect_number_in_a_paragraph():
    _, ok = d.confirm([para("Total 120"), para("Words only")], [para("Total 126"), para("Words only")])
    assert ok == {1}


def test_suspect_number_in_a_heading():
    _, ok = d.confirm([head("Prices 2025")], [head("Prices 2024")])
    assert ok == set()


def test_numbers_swapped_between_paragraphs_are_not_confirmed():
    first = [para("Bike costs 15."), para("Helmet costs 18.")]
    second = [para("Bike costs 18."), para("Helmet costs 15.")]
    _, ok = d.confirm(first, second)
    assert ok == set()


def test_number_moved_between_paragraph_and_row_is_not_confirmed_in_the_paragraph():
    first = [para("Sale price 15."), table(["Bike", "18"])]
    second = [para("Sale price 18."), table(["Bike", "15"])]
    out, ok = d.confirm(first, second)
    assert ok == set() and confirmed_rows(out, ok) == []


def test_different_paragraph_counts_confirm_no_paragraph_with_a_number():
    first = [head("Prices"), para("Bike 15"), para("Helmet 18")]
    second = [head("Prices"), para("Bike 15 Helmet 18")]
    _, ok = d.confirm(first, second)
    assert ok == {0}


def test_empty_second_read_confirms_nothing_with_a_number():
    first = [head("Prices"), para("Bike 15"), table(["Road", ""], ["Bike", "15"])]
    out, ok = d.confirm(first, [])
    assert [out[i].text for i in sorted(ok) if out[i].kind != "table"] == ["Prices"]
    assert confirmed_rows(out, ok) == [["Road", ""]]
    assert unconfirmed_rows(out, ok) == [["Bike", "15"]]


def test_second_read_with_a_minus_sign_the_first_lacks_is_not_confirmed():
    out, ok = d.confirm([table(["Margin", "3.2%"])], [table(["Margin", "-3.2%"])])
    assert confirmed_rows(out, ok) == []


# --- confirm: shape of the result ----------------------------------------------------------


def test_figures_pass_through_and_are_never_confirmed():
    f1, f2 = fig("a" * 64, text="caption says 99"), fig("b" * 64)
    first = [f1, para("Bike 15"), f2]
    out, ok = d.confirm(first, text="Bike 15")
    assert out == first
    assert ok == {1}
    out, ok = d.confirm(first, [para("Bike 15")])
    assert out == first
    assert ok == {1}


def test_indexes_refer_to_the_returned_list_after_a_split():
    first = [fig(), table(["Bike", "15"], ["Helmet", "19"]), para("Lamp 20"), para("Bell 5")]
    out, ok = d.confirm(first, text="Bike 15 Helmet 18 Lamp 20 Bell 4")
    assert [e.kind for e in out] == ["figure", "table", "table", "text", "text"]
    assert ok == {1, 3}
    assert out[3].text == "Lamp 20"


def test_split_keeps_the_continued_flag_of_the_original_table():
    out, _ = d.confirm([table(["Bike", "19"], continued=True)], text="Bike 18")
    assert [e.continued for e in out] == [True]
    out, _ = d.confirm([table(["Bike", "15"], ["Helmet", "19"], continued=True)], text="Bike 15 Helmet 18")
    assert [e.continued for e in out] == [True, True]


def test_confirm_does_not_mutate_its_inputs():
    first, second = page_a(), page_a()
    second[2].rows[0] = ["Bike", "16"]
    before = [e.model_dump() for e in first]
    d.confirm(first, second)
    assert [e.model_dump() for e in first] == before


# --- the key safety property: a touched row is never confirmed ------------------------------


def _random_number(rng: random.Random) -> str:
    form = rng.randrange(4)
    if form == 0:
        return str(rng.randint(0, 999))
    if form == 1:
        return f"{rng.randint(1000, 999_999):,}"
    if form == 2:
        return f"{rng.uniform(0, 5000):.2f}"
    return f"{rng.randint(0, 100)}%"


def _random_page(rng: random.Random) -> list[Element]:
    tables = []
    for t in range(rng.randint(1, 3)):
        width = rng.randint(2, 4)
        header = ("Item", *(f"Col {string.ascii_uppercase[c]}" for c in range(width)))
        rows = [[f"Row {string.ascii_uppercase[r]}{string.ascii_lowercase[t]}",
                 *(_random_number(rng) for _ in range(width))] for r in range(rng.randint(2, 8))]
        tables.append(table(*rows, header=header))
    return tables


def _change_one_digit(rng: random.Random, page: list[Element]) -> None:
    row = rng.choice(rng.choice(page).rows)
    col = rng.randrange(1, len(row))
    cell = row[col]
    i = rng.choice([i for i, ch in enumerate(cell) if ch.isdigit()])
    row[col] = cell[:i] + rng.choice([c for c in string.digits if c != cell[i]]) + cell[i + 1:]


def _swap_in_row(rng: random.Random, page: list[Element]) -> None:
    row = rng.choice(rng.choice(page).rows)
    a, b = rng.sample(range(1, len(row)), 2)
    row[a], row[b] = row[b], row[a]


def _swap_between_rows(rng: random.Random, page: list[Element]) -> None:
    t = rng.choice(page)
    r1, r2 = rng.sample(t.rows, 2)
    col = rng.randrange(1, len(r1))
    r1[col], r2[col] = r2[col], r1[col]


TOUCHES: list[Callable[[random.Random, list[Element]], None]] = [
    _change_one_digit, _swap_in_row, _swap_between_rows]


def _layer_of(page: list[Element]) -> str:
    lines = []
    for t in page:
        lines += t.header
        lines += [cell for row in t.rows for cell in row]
    return "\n".join(lines)


def _check_rounds(confirm_against: Callable[[list[Element], list[Element]], tuple[list[Element], set[int]]],
                  seed: int) -> None:
    rng = random.Random(seed)
    touched_rounds = 0
    for _ in range(300):
        truth = _random_page(rng)
        first = [t.model_copy(deep=True) for t in truth]
        for _ in range(rng.randint(0, 4)):
            rng.choice(TOUCHES)(rng, first)
        true_rows = {r[0]: r for t in truth for r in t.rows}
        touched = {r[0] for t in first for r in t.rows if r != true_rows[r[0]]}
        out, ok = confirm_against(first, truth)
        confirmed = confirmed_rows(out, ok)
        assert all(r == true_rows[r[0]] for r in confirmed), (first, truth)
        assert not touched & {r[0] for r in confirmed}
        if touched:
            touched_rounds += 1
        else:
            assert out == first
            assert ok == set(range(len(first)))
    assert touched_rounds > 150


def test_a_touched_row_is_never_confirmed_by_a_second_read():
    _check_rounds(lambda first, truth: d.confirm(first, truth), seed=7)


def test_a_touched_row_is_never_confirmed_by_the_text_layer():
    _check_rounds(lambda first, truth: d.confirm(first, text=_layer_of(truth)), seed=11)


# --- one caption, one page read (scripted vision) ------------------------------------------


class ScriptedVision:
    """Replies from a queue, in order; records every prompt it was asked."""

    def __init__(self, *texts: str, model: str = "scripted-1") -> None:
        self.model = model
        self.queue = [d.VisionReply(t, input_tokens=10, output_tokens=5, cost_usd=0.001, latency_ms=3)
                      for t in texts]
        self.prompts: list[str] = []

    def ask(self, image_png: bytes, prompt: str, *, system: str, max_tokens: int) -> d.VisionReply:
        self.prompts.append(prompt)
        return self.queue.pop(0)


PNG = b"\x89PNG not really a picture"
CAPTION = '{"kind": "photo", "caption": "A  red\\n bike.", "visible_text": "  SALE   15%  "}'


def test_caption_from_plain_json_collapses_whitespace():
    v = ScriptedVision(CAPTION)
    cap, usage = d.caption_image(v, PNG)
    assert cap is not None
    assert (cap.kind, cap.caption, cap.visible_text) == ("photo", "A red bike.", "SALE 15%")
    assert cap.image == sha256(PNG)
    assert (usage.model, usage.prompt_version) == ("scripted-1", d.CAPTION_PROMPT_VERSION)
    assert cap.usage == usage
    assert v.prompts == [d.CAPTION_PROMPT]


@pytest.mark.parametrize("reply", [f"```json\n{CAPTION}\n```", f"Here is the JSON:\n{CAPTION}\nDone."])
def test_caption_inside_a_fence_or_after_a_preamble(reply):
    cap, _ = d.caption_image(ScriptedVision(reply), PNG)
    assert cap is not None and cap.caption == "A red bike."


def test_caption_retries_once_and_sums_usage():
    v = ScriptedVision("not json at all", CAPTION)
    cap, usage = d.caption_image(v, PNG)
    assert cap is not None and cap.caption == "A red bike."
    assert len(v.prompts) == 2
    assert v.prompts[1].startswith(d.CAPTION_PROMPT) and "not valid JSON" in v.prompts[1]
    assert (usage.input_tokens, usage.output_tokens, usage.latency_ms) == (20, 10, 6)
    assert usage.cost_usd == pytest.approx(0.002)


def test_caption_invalid_twice_is_none_but_still_costs():
    v = ScriptedVision("garbage", "{still garbage")
    cap, usage = d.caption_image(v, PNG)
    assert cap is None
    assert len(v.prompts) == 2
    assert usage.input_tokens == 20 and usage.cost_usd == pytest.approx(0.002)


def test_caption_with_an_unknown_kind_becomes_other():
    v = ScriptedVision('{"kind": "table", "caption": "A price table.", "visible_text": ""}')
    cap, _ = d.caption_image(v, PNG)
    assert cap is not None and (cap.kind, cap.caption) == ("other", "A price table.")
    assert len(v.prompts) == 1


def read_json(*elements: dict) -> str:
    return json.dumps({"elements": list(elements)})


def test_read_page_pads_rows_and_clamps_heading_levels():
    reply = read_json(
        {"kind": "heading", "level": 0, "text": "Price   list"},
        {"kind": "heading", "level": 7, "text": "Small"},
        {"kind": "heading", "text": "No level"},
        {"kind": "text", "text": " Valid\nfrom 1 May. "},
        {"kind": "table", "text": "T", "header": ["Item", "Price"],
         "rows": [["Bike"], ["Helmet", " 18 ", "x"]]})
    read = d.read_page(ScriptedVision(reply), PNG, 4)
    assert (read.page, read.image, read.usage.prompt_version) == (4, sha256(PNG), d.READ_PROMPT_VERSION)
    h1, h2, h3, p, t = read.elements
    assert [h1.level, h2.level, h3.level] == [1, 3, 1]
    assert h1.text == "Price list" and p.text == "Valid from 1 May." and p.level is None
    assert t.rows == [["Bike", "", ""], ["Helmet", "18", "x"]]
    assert t.header == ["Item", "Price"]
    assert all(e.read_by == "model" and e.page == 4 for e in read.elements)


def test_read_page_pads_rows_to_a_wider_header():
    reply = read_json({"kind": "table", "header": ["A", "B", "C"], "rows": [["x"], ["y", "1"]]})
    (t,) = d.read_page(ScriptedVision(reply), PNG, 1).elements
    assert t.rows == [["x", "", ""], ["y", "1", ""]]


def test_read_page_unknown_element_kind_becomes_text():
    reply = read_json({"kind": "list", "text": "Bike 15"}, {"kind": "footer", "text": "Page 2"})
    read = d.read_page(ScriptedVision(reply), PNG, 1)
    assert [(e.kind, e.text) for e in read.elements] == [("text", "Bike 15"), ("text", "Page 2")]


def test_read_page_invalid_twice_is_an_empty_read_with_usage():
    v = ScriptedVision("nope", '{"elements": [{"kind": "text", "text": 5, "rows": "x"}]}')
    read = d.read_page(v, PNG, 2)
    assert read.elements == [] and read.page == 2
    assert read.usage.input_tokens == 20
    assert len(v.prompts) == 2


def test_read_page_refuses_numeric_cells_written_as_json_numbers():
    # Safe failure: 15.50 as a JSON number would lose a digit if coerced, so the read is refused.
    reply = read_json({"kind": "table", "header": ["Item", "Price"], "rows": [["Bike", 15.50]]})
    read = d.read_page(ScriptedVision(reply, reply), PNG, 1)
    assert read.elements == []


# --- BedrockVision with a fake client ------------------------------------------------------


class FakeBedrock:
    def __init__(self, response: dict | None = None, error: Exception | None = None) -> None:
        self.response, self.error = response, error
        self.requests: list[dict] = []

    def converse(self, **kwargs):
        self.requests.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class ServiceError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


GEMMA = "google.gemma-3-12b-it"
REPLY = {"output": {"message": {"content": [{"text": "hello "}, {"text": "world"}]}},
         "usage": {"inputTokens": 1200, "outputTokens": 80}}


def test_bedrock_request_shape():
    client = FakeBedrock(REPLY)
    d.BedrockVision(GEMMA, client=client).ask(PNG, "describe", system="sys", max_tokens=321)
    assert client.requests == [{
        "modelId": GEMMA,
        "system": [{"text": "sys"}],
        "messages": [{"role": "user", "content": [
            {"image": {"format": "png", "source": {"bytes": PNG}}}, {"text": "describe"}]}],
        "inferenceConfig": {"maxTokens": 321, "temperature": 0}}]


def test_bedrock_reply_tokens_and_cost():
    reply = d.BedrockVision(GEMMA, client=FakeBedrock(REPLY)).ask(PNG, "p", system="s", max_tokens=9)
    assert reply.text == "hello world"
    assert (reply.input_tokens, reply.output_tokens) == (1200, 80)
    assert reply.cost_usd == pricing.estimate_cost(GEMMA, 1200, 80)
    assert reply.cost_usd > 0


def test_bedrock_unknown_price_refuses_before_any_call():
    client = FakeBedrock(REPLY)
    with pytest.raises(pricing.UnknownPrice):
        d.BedrockVision("no-such-vision-model", client=client)
    assert client.requests == []


def test_bedrock_throttling_raises_throttled():
    vision = d.BedrockVision(GEMMA, client=FakeBedrock(error=ServiceError("ThrottlingException")))
    with pytest.raises(d.Throttled):
        vision.ask(PNG, "p", system="s", max_tokens=9)


def test_bedrock_other_error_propagates_unchanged():
    err = ServiceError("ValidationException")
    vision = d.BedrockVision(GEMMA, client=FakeBedrock(error=err))
    with pytest.raises(ServiceError) as caught:
        vision.ask(PNG, "p", system="s", max_tokens=9)
    assert caught.value is err


class HttpError(Exception):
    def __init__(self) -> None:
        super().__init__("502")
        self.response = object()          # an HTTP response object, not a botocore dict


def test_bedrock_error_with_a_non_dict_response_propagates_unchanged():
    vision = d.BedrockVision(GEMMA, client=FakeBedrock(error=HttpError()))
    with pytest.raises(HttpError):
        vision.ask(PNG, "p", system="s", max_tokens=9)


# --- describe end to end -------------------------------------------------------------------


def digital_pdf(*pages: list[str]) -> bytes:
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 300))
    for lines in pages:
        for n, line in enumerate(lines):
            c.drawString(40, 260 - 20 * n, line)
        c.showPage()
    c.save()
    return buf.getvalue()


def scanned_pdf() -> bytes:
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    image = Image.new("RGB", (200, 150), "white")
    ImageDraw.Draw(image).rectangle((20, 20, 180, 60), fill="black")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 300))
    c.drawImage(ImageReader(image), 0, 0, 400, 300)
    c.showPage()
    c.save()
    return buf.getvalue()


def photo_png(colour: str = "red") -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(buf, format="PNG")
    return buf.getvalue()


def page(number: int, kind: str, *elements: Element) -> Page:
    return Page(number=number, kind=kind, width=400, height=300, hash=f"h{number}",
                elements=[e.model_copy(update={"page": number}) for e in elements])


def parsed(*pages: Page, images: dict[str, bytes] | None = None) -> ParseResult:
    doc = ParsedDoc(doc_id="price-list", sha256="0" * 64, parser="own@1", pages=list(pages))
    return ParseResult(doc=doc, images=images or {})


def caption_json(text: str) -> str:
    return json.dumps({"kind": "photo", "caption": text, "visible_text": ""})


def code_para(text: str) -> Element:
    return Element(kind="text", page=1, text=text)


class CostlyVision(d.FakeVision):
    def ask(self, image_png: bytes, prompt: str, *, system: str, max_tokens: int) -> d.VisionReply:
        reply = super().ask(image_png, prompt, system=system, max_tokens=max_tokens)
        reply.cost_usd = 0.001
        return reply


@pytest.fixture
def cache(tmp_path):
    return LocalBlobs(tmp_path / "cache")


@pytest.fixture(scope="module")
def scan():
    pdf = scanned_pdf()
    larger = render_page(pdf, 1, PAGE_RENDER_SCALE * d.SECOND_READ_SCALE)
    return pdf, sha256(render_page(pdf, 1)), sha256(larger)


READ_A = read_json({"kind": "heading", "level": 1, "text": "Price list"},
                   {"kind": "table", "header": ["Item", "Price"], "rows": [["Bike", "15"], ["Helmet", "18"]]})
READ_B = read_json({"kind": "heading", "level": 1, "text": "Price list"},
                   {"kind": "table", "header": ["Item", "Price"], "rows": [["Bike", "15"], ["Helmet", "19"]]})


def test_digital_figure_is_captioned_once_and_then_served_from_the_cache(cache):
    png = photo_png()
    h = sha256(png)
    pr = parsed(page(1, "digital", code_para("Bikes"), fig(h)), images={h: png})
    pdf = digital_pdf(["Bikes"])
    vision = d.FakeVision(captions={h: caption_json("A red bike.")})
    out = d.describe(pr, pdf, vision, cache)
    assert vision.calls == [("caption", h)]
    assert (out.calls, out.cached) == (1, 0)
    assert out.captions[h].caption == "A red bike."
    assert cache.get(d.caption_key(h, vision.model)) is not None

    again = d.FakeVision()
    out2 = d.describe(pr, pdf, again, cache)
    assert again.calls == []
    assert (out2.calls, out2.cached) == (0, 1)
    assert out2.captions[h].caption == "A red bike."


def test_same_picture_on_two_pages_is_captioned_once(cache):
    png = photo_png()
    h = sha256(png)
    pr = parsed(page(1, "digital", fig(h)), page(2, "digital", fig(h)), images={h: png})
    vision = d.FakeVision()
    out = d.describe(pr, digital_pdf(["a"], ["b"]), vision, cache)
    assert vision.calls == [("caption", h)]
    assert out.calls == 1 and list(out.captions) == [h]


def test_figure_with_parser_text_is_not_captioned(cache):
    png = photo_png()
    h = sha256(png)
    vision = d.FakeVision()
    out = d.describe(parsed(page(1, "digital", fig(h, text="A bike.")), images={h: png}),
                     digital_pdf(["a"]), vision, cache)
    assert vision.calls == [] and out.captions == {} and out.calls == 0


def test_figure_without_bytes_adds_one_note_and_is_not_retried(cache):
    h = "c" * 64
    vision = d.FakeVision()
    pr = parsed(page(1, "digital", fig(h)), page(2, "digital", fig(h)))
    out = d.describe(pr, digital_pdf(["a"], ["b"]), vision, cache)
    assert vision.calls == []
    assert out.notes == [f"page 1: picture {h[:12]} has no bytes"]


def test_caption_that_never_parses_adds_a_note_and_is_not_cached(cache):
    png = photo_png()
    h = sha256(png)
    vision = d.FakeVision(captions={h: "garbage"})
    out = d.describe(parsed(page(1, "digital", fig(h)), images={h: png}), digital_pdf(["a"]), vision, cache)
    assert out.captions == {}
    assert out.notes == [f"page 1: no caption for picture {h[:12]}"]
    assert cache.get(d.caption_key(h, vision.model)) is None


def test_failed_caption_calls_are_counted(cache):
    png = photo_png()
    h = sha256(png)
    vision = CostlyVision(captions={h: "garbage"})
    out = d.describe(parsed(page(1, "digital", fig(h)), images={h: png}), digital_pdf(["a"]), vision, cache)
    assert len(vision.calls) == 2
    assert (out.calls, out.cached) == (2, 0)          # one caption attempt, two model calls
    assert out.cost_usd == pytest.approx(0.002)


def test_failed_caption_of_a_repeated_picture_is_asked_once(cache):
    png = photo_png()
    h = sha256(png)
    vision = d.FakeVision(captions={h: "garbage"})
    pr = parsed(page(1, "digital", fig(h)), page(2, "digital", fig(h)), images={h: png})
    out = d.describe(pr, digital_pdf(["a"], ["b"]), vision, cache)
    assert len(vision.calls) == 2
    assert len(out.notes) == 1


def test_scan_is_read_twice_on_two_renderings(cache, scan):
    pdf, h1, h2 = scan
    assert h1 != h2
    vision = d.FakeVision(reads={h1: READ_A, h2: READ_A})
    out = d.describe(parsed(page(1, "scanned")), pdf, vision, cache)
    assert vision.calls == [("read", h1), ("read", h2)]
    els = out.doc.pages[0].elements
    assert [e.kind for e in els] == ["heading", "table"]
    assert els[1].rows == [["Bike", "15"], ["Helmet", "18"]]
    assert all(e.read_by == "model" and e.page == 1 for e in els)
    assert out.confirmed == {(1, 0), (1, 1)}
    assert (out.calls, out.cached, out.notes) == (2, 0, [])


def test_second_rendering_is_larger(scan):
    from PIL import Image
    pdf, _, _ = scan
    small = Image.open(io.BytesIO(render_page(pdf, 1))).size
    large = Image.open(io.BytesIO(render_page(pdf, 1, PAGE_RENDER_SCALE * d.SECOND_READ_SCALE))).size
    assert large[0] > small[0] and large[1] > small[1]


def test_scan_second_read_by_another_model_uses_the_same_image(cache, scan):
    pdf, h1, _ = scan
    vision = d.FakeVision(reads={h1: READ_A})
    other = d.FakeVision(reads={h1: READ_A}, model="other")
    out = d.describe(parsed(page(1, "scanned")), pdf, vision, cache, d.DescribeOptions(second=other))
    assert vision.calls == [("read", h1)]
    assert other.calls == [("read", h1)]
    assert out.confirmed == {(1, 0), (1, 1)}


def test_second_vision_with_the_same_model_name_is_refused(cache, scan):
    pdf, h1, _ = scan
    vision = d.FakeVision(reads={h1: READ_A})
    twin = d.FakeVision(reads={h1: READ_B}, model=vision.model)
    with pytest.raises(ValueError):
        d.describe(parsed(page(1, "scanned")), pdf, vision, cache, d.DescribeOptions(second=twin))
    assert vision.calls == [] and twin.calls == []


def test_scan_reads_that_disagree_on_one_row_split_the_table(cache, scan):
    pdf, h1, h2 = scan
    vision = d.FakeVision(reads={h1: READ_A, h2: READ_B})
    out = d.describe(parsed(page(1, "scanned")), pdf, vision, cache)
    els = out.doc.pages[0].elements
    assert [e.rows for e in els[1:]] == [[["Bike", "15"]], [["Helmet", "18"]]]
    assert els[2].continued
    assert out.confirmed == {(1, 0), (1, 1)}


def test_unreadable_scan_gives_no_elements_and_a_note(cache, scan):
    pdf, h1, h2 = scan
    vision = d.FakeVision(reads={h1: "garbage", h2: "garbage"})
    out = d.describe(parsed(page(1, "scanned")), pdf, vision, cache)
    assert out.doc.pages[0].elements == []
    assert out.confirmed == set()
    assert out.notes == ["page 1: the scan could not be read"]
    assert cache.get(d.read_key(h1, vision.model)) is None          # an empty read is not cached


def test_scan_reads_come_from_the_cache_the_second_time(cache, scan):
    pdf, h1, h2 = scan
    pr = parsed(page(1, "scanned"))
    d.describe(pr, pdf, d.FakeVision(reads={h1: READ_A, h2: READ_A}), cache)
    again = d.FakeVision()
    out = d.describe(pr, pdf, again, cache)
    assert again.calls == []
    assert (out.calls, out.cached) == (0, 2)
    assert out.confirmed == {(1, 0), (1, 1)}


def ocr_table(*rows: list[str]) -> Element:
    return table(*rows).model_copy(update={"read_by": "ocr"})


def test_digital_ocr_page_is_confirmed_by_its_own_text_layer(cache):
    pdf = digital_pdf(["Item Price", "Bike 15", "Helmet 18"])
    vision = d.FakeVision()
    pr = parsed(page(1, "digital", ocr_table(["Bike", "15"], ["Helmet", "19"])))
    out = d.describe(pr, pdf, vision, cache)
    assert vision.calls == []
    els = out.doc.pages[0].elements
    assert [e.rows for e in els] == [[["Bike", "15"]], [["Helmet", "19"]]]
    assert out.confirmed == {(1, 0)}
    assert out.calls == 0


def test_scanned_ocr_page_gets_exactly_one_vision_read(cache, scan):
    pdf, h1, h2 = scan
    vision = d.FakeVision(reads={h2: read_json(
        {"kind": "table", "header": ["Item", "Price"], "rows": [["Bike", "15"], ["Helmet", "18"]]})})
    pr = parsed(page(1, "scanned", ocr_table(["Bike", "15"], ["Helmet", "18"])))
    out = d.describe(pr, pdf, vision, cache)
    assert vision.calls == [("read", h2)]
    assert out.confirmed == {(1, 0)}
    assert out.doc.pages[0].elements[0].read_by == "ocr"


def test_describe_does_not_mutate_its_input(cache, scan):
    pdf, h1, h2 = scan
    pr = parsed(page(1, "scanned", ocr_table(["Bike", "15"], ["Helmet", "18"])))
    before = pr.model_dump()
    d.describe(pr, pdf, d.FakeVision(reads={h2: READ_B}), cache)
    assert pr.model_dump() == before


def test_cost_counts_only_calls_made_now(cache, scan):
    pdf, h1, h2 = scan
    png = photo_png()
    h = sha256(png)
    pr = parsed(page(1, "scanned"), images={h: png})
    pr.doc.pages.append(page(2, "digital", fig(h)))
    out = d.describe(pr, pdf, CostlyVision(reads={h1: READ_A, h2: READ_A}), cache)
    assert (out.calls, out.cached) == (3, 0)
    assert out.cost_usd == pytest.approx(0.003)
    out2 = d.describe(pr, pdf, CostlyVision(), cache)
    assert (out2.calls, out2.cached) == (0, 3)
    assert out2.cost_usd == 0


# --- found on the first real run (16 Dec 2026) -----------------------------------------------

def test_second_reader_from_the_same_vendor_is_refused(cache):
    first = d.FakeVision(model="google.gemma-3-12b-it")
    for second in ("google.gemma-3-27b-it", "google.gemma-3-12b-it"):
        with pytest.raises(ValueError, match="another vendor"):
            d.describe(parsed(page(1, "digital")), digital_pdf(["a"]), first, cache,
                       d.DescribeOptions(second=d.FakeVision(model=second)))
    d.describe(parsed(page(1, "digital")), digital_pdf(["a"]), first, cache,
               d.DescribeOptions(second=d.FakeVision(model="qwen.qwen3-vl-235b-a22b")))


def test_vendor_strips_the_region_prefix():
    assert d.vendor("apac.amazon.nova-lite-v1:0") == "amazon"
    assert d.vendor("amazon.nova-lite-v1:0") == "amazon"
    assert d.vendor("google.gemma-3-12b-it") == "google"
    assert d.vendor("qwen.qwen3-vl-235b-a22b") == "qwen"


def test_a_large_scan_is_sent_as_jpeg_under_the_limit():
    import io
    import random

    from PIL import Image

    from agentic_reporting.data.ingest.pdfpages import for_model
    rnd = random.Random(7)
    img = Image.new("RGB", (2000, 2600))
    img.putdata([(rnd.randrange(256),) * 3 for _ in range(2000 * 2600)])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    assert buf.tell() > 1_000_000
    data, fmt = for_model(buf.getvalue())
    assert fmt == "jpeg" and len(data) <= 1_000_000
    small = photo_png()
    assert for_model(small) == (small, "png")
