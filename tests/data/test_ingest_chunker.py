"""ingest.chunker: parsed pages -> stamped chunks. Documents are built by hand, small and readable."""

from __future__ import annotations

import pytest

from agentic_reporting.data.ingest import chunker
from agentic_reporting.data.ingest.chunker import MAX_TEXT_CHARS, Stamps, chunk, furniture
from agentic_reporting.data.ingest.model import EVERYONE, SOURCE, Caption, Element, Page, ParsedDoc, Usage

HEADER = ["Product", "Number", "Colour", "Size", "List price", "Dealer price"]


def heading(text: str, level: int = 1, **kw) -> Element:
    return Element(kind="heading", page=0, text=text, level=level, **kw)


def paragraph(text: str, **kw) -> Element:
    return Element(kind="text", page=0, text=text, **kw)


def table(rows: list[list[str]], header: list[str] | None = None, title: str = "", **kw) -> Element:
    return Element(kind="table", page=0, text=title, header=HEADER if header is None else header,
                   rows=rows, **kw)


def figure(image: str | None = None, text: str = "", **kw) -> Element:
    return Element(kind="figure", page=0, image=image, text=text, **kw)


def page(n: int, *elements: Element) -> Page:
    return Page(number=n, kind="digital", width=595, height=842, hash=f"h{n}",
                elements=[e.model_copy(update={"page": n}) for e in elements])


def doc(*pages: Page) -> ParsedDoc:
    return ParsedDoc(doc_id="price-list", sha256="abc123", parser="own@1", pages=list(pages))


def bike(i: int, size: str = "42") -> list[str]:
    return [f"Mountain-{i} Black, {size}", f"BK-M{i}B-{size}", "Black", size, f"{i},294.99", "1,376.99"]


# --- furniture ----------------------------------------------------------------------------------

def test_footer_removed_across_three_pages_even_though_page_numbers_differ():
    d = doc(*(page(n, heading("Price list 2014"),
                   paragraph(f"Body text on page {['one', 'two', 'three'][n - 1]}."),
                   paragraph(f"Adventure Works - page {n} of 3")) for n in (1, 2, 3)))
    assert furniture(d) == {"price list", "adventure works - page of"}
    chunks = chunk(d, title="Price list")
    assert [c.text for c in chunks] == ["Body text on page one.\n\nBody text on page two.\n\n"
                                        "Body text on page three."]
    assert "Adventure" not in chunks[0].text and chunks[0].meta["section"] == ""


def test_furniture_needs_more_than_half_and_at_least_two_pages():
    two_of_three = doc(page(1, paragraph("Draft")), page(2, paragraph("Draft")), page(3, paragraph("x")))
    assert "draft" in furniture(two_of_three)
    two_of_four = doc(page(1, paragraph("Draft")), page(2, paragraph("Draft")),
                      page(3, paragraph("x")), page(4, paragraph("y")))
    assert "draft" not in furniture(two_of_four)
    assert furniture(doc(page(1, paragraph("Only once"), paragraph("Only once")))) == set()


# --- text -----------------------------------------------------------------------------------------

def test_heading_path_carries_over_a_page_break_and_levels_reset():
    d = doc(page(1, heading("Bikes", 1), heading("Road Bikes", 2), paragraph("Fast bikes.")),
            page(2, paragraph("Light frames."), heading("Mountain Bikes", 2), paragraph("Rugged bikes."),
                 heading("Accessories", 1), paragraph("Helmets and locks.")))
    chunks = chunk(d, title="Price list")
    assert [(c.meta["section"], c.meta["pages"]) for c in chunks] == [
        ("Bikes > Road Bikes", [1, 2]), ("Bikes > Mountain Bikes", [2]), ("Accessories", [2])]
    assert chunks[0].text == "Fast bikes.\n\nLight frames."
    assert chunks[0].title == "Price list, page 1, Bikes > Road Bikes"
    assert chunks[0].id == "doc:price-list:p1:t2"


def test_heading_without_text_gives_no_chunk():
    d = doc(page(1, heading("Bikes"), heading("Road Bikes", 2), heading("Accessories"), paragraph("Locks.")))
    assert [c.title for c in chunk(d, title="P")] == ["P, page 1, Accessories"]


def test_long_section_is_cut_only_at_paragraph_and_sentence_ends():
    sentence = "The frame is light and stiff for long climbs."          # 45 chars
    paras = [" ".join([sentence] * 6) for _ in range(5)]                 # ~275 chars each
    long_para = " ".join(f"Sentence number {i} keeps the rider comfortable." for i in range(80))
    d = doc(page(1, heading("Bikes"), *(paragraph(p) for p in paras), paragraph(long_para),
                 paragraph("Short closing note.")))
    chunks = chunk(d, title="P")
    assert len(chunks) > 3
    for c in chunks:
        assert len(c.text) <= MAX_TEXT_CHARS
        assert c.text.endswith(".")
        for piece in c.text.split("\n\n"):
            assert piece.startswith(("The frame", "Sentence number", "Short closing"))
    joined = " ".join(c.text.replace("\n\n", " ") for c in chunks)
    assert joined == " ".join([*paras, long_para, "Short closing note."])
    long_ids = [c.id for c in chunks if c.id.startswith("doc:price-list:p1:t6")]
    assert len(long_ids) > 1 and long_ids[0] == "doc:price-list:p1:t6:1"


def test_one_overlong_sentence_stays_whole():
    words = "word " * 300
    d = doc(page(1, paragraph(words.strip() + ".")))
    [c] = chunk(d, title="P")
    assert len(c.text) > MAX_TEXT_CHARS          # never cut inside a sentence


# --- tables ---------------------------------------------------------------------------------------

def test_group_rows_give_one_chunk_per_group_and_every_row_names_every_column():
    rows = [["Road Bikes", "", "", "", "", ""], bike(150), bike(250),
            ["", "Mountain Bikes", "", "", "", ""], bike(200), bike(300), bike(400)]
    d = doc(page(1, heading("Bikes"), table(rows, title="Bikes 2014")))
    chunks = chunk(d, title="Price list")
    assert [c.meta["group"] for c in chunks] == ["Road Bikes", "Mountain Bikes"]
    assert [c.meta["rows"] for c in chunks] == [2, 3]
    first = chunks[0].text.splitlines()
    assert first[0] == "Table: Bikes 2014. Group: Road Bikes."
    assert first[1] == ("Product: Mountain-150 Black, 42; Number: BK-M150B-42; Colour: Black; Size: 42; "
                        "List price: 150,294.99; Dealer price: 1,376.99.")
    for c in chunks:
        for line in c.text.splitlines()[1:]:
            assert all(f"{h}: " in line for h in HEADER)
    assert chunks[0].title == "Price list, page 1, Bikes, table Bikes 2014"
    assert [c.id for c in chunks] == ["doc:price-list:p1:tb1:1", "doc:price-list:p1:tb1:2"]
    assert chunks[0].meta["kind"] == "table"


def test_empty_cells_are_skipped():
    d = doc(page(1, table([["Cable lock", "LK-1", "", "", "25.00", ""]])))
    assert chunk(d, title="P")[0].text == "Product: Cable lock; Number: LK-1; List price: 25.00."


def test_table_without_groups_is_cut_every_ten_rows():
    d = doc(page(1, heading("Bikes"), heading("Road Bikes", 2), table([bike(i) for i in range(100, 123)])))
    chunks = chunk(d, title="Price list")
    assert [c.meta["rows"] for c in chunks] == [10, 10, 3]
    assert all(c.meta["group"] is None for c in chunks)
    assert chunks[0].title == "Price list, page 1, Bikes > Road Bikes, table"
    assert not chunks[0].text.startswith("Table:")


def test_fifteen_row_cap_inside_one_group_keeps_the_label():
    rows = [["Road Bikes", "", "", "", "", ""], *(bike(i) for i in range(100, 120))]
    chunks = chunk(doc(page(1, table(rows))), title="P")
    assert [c.meta["rows"] for c in chunks] == [15, 5]
    assert all(c.text.startswith("Group: Road Bikes.") for c in chunks)


def test_continued_table_keeps_header_title_and_group_over_the_page_break():
    p1 = page(1, heading("Bikes"),
              table([["Road Bikes", "", "", "", "", ""], bike(150), bike(250)], title="Bikes"),
              paragraph("Adventure Works"))
    p2 = page(2, heading("Bikes"), table([bike(350), ["Touring Bikes", "", "", "", "", ""], bike(450)],
                                header=[], continued=True), paragraph("Adventure Works"))
    p3 = page(3, paragraph("Adventure Works"), table([bike(550)], header=list(HEADER), continued=True))
    chunks = chunk(doc(p1, p2, p3), title="P")
    assert [(c.meta["group"], c.meta["rows"], c.meta["pages"]) for c in chunks] == [
        ("Road Bikes", 3, [1, 2]), ("Touring Bikes", 2, [2, 3])]
    assert chunks[0].text.splitlines()[0] == "Table: Bikes. Group: Road Bikes."
    assert "Product: Mountain-350 Black, 42; Number: BK-M350B-42" in chunks[0].text
    assert chunks[1].text.splitlines()[0] == "Table: Bikes. Group: Touring Bikes."
    assert all(f"{h}: " in line for line in chunks[1].text.splitlines()[1:] for h in HEADER)
    assert chunks[1].id == "doc:price-list:p2:tb1"


def test_header_less_table_uses_column_numbers():
    d = doc(page(1, table([["Cable lock", "25.00"]], header=[])))
    assert chunk(d, title="P")[0].text == "Column 1: Cable lock; Column 2: 25.00."


# --- figures --------------------------------------------------------------------------------------

def cap(image: str, kind: str = "photo", caption: str = "A black mountain bike on a trail.",
        visible: str = "") -> Caption:
    return Caption(image=image, kind=kind, caption=caption, visible_text=visible,
                   usage=Usage(model="vision-x", prompt_version="caption@2"))


def test_figures_with_caption_visible_text_placeholder_and_none():
    d = doc(page(1, heading("Bikes"), figure("s1"), figure("s2"), figure("s3"), figure("s4"), figure(None),
                 figure("s5", text="Figure 3: frame.")),
            page(2, figure("s1")))
    captions = {"s1": cap("s1"), "s2": cap("s2", "chart", "Sales by month.", "Total 2,294"),
                "s3": cap("s3", "placeholder", ""), "s4": cap("s4", "logo", "Logo.")}
    chunks = chunk(d, captions, title="Price list")
    assert [c.text for c in chunks] == [
        "A black mountain bike on a trail.", "Sales by month. Text in the picture: Total 2,294",
        "Figure 3: frame.", "A black mountain bike on a trail."]
    assert [c.id for c in chunks] == ["doc:price-list:p1:fig1", "doc:price-list:p1:fig2",
                                      "doc:price-list:p1:fig6", "doc:price-list:p2:fig0"]
    m = chunks[0].meta
    assert (m["kind"], m["image"]) == ("figure", "s1")
    assert (m["model"], m["prompt_version"]) == ("vision-x", "caption@2")
    # A caption with no digit claims no number; the chart's caption holds one, so it is a claim.
    assert (m["read_by"], m["confirmed"]) == ("model", True)
    assert chunks[1].meta["confirmed"] is False
    assert chunks[0].title == "Price list, page 1, Bikes, picture"
    assert chunks[2].meta["read_by"] == "code" and chunks[2].meta["model"] == ""


def test_confirmed_figure():
    d = doc(page(1, figure("s1")))
    [c] = chunk(d, {"s1": cap("s1")}, title="P", stamps=Stamps(confirmed={(1, 0)}))
    assert (c.meta["read_by"], c.meta["confirmed"]) == ("model", True)


# --- ids, entities, stamps -----------------------------------------------------------------------

def _sample(later: str = "Helmets.") -> ParsedDoc:
    return doc(page(1, heading("Bikes"), paragraph("Road bikes."), table([bike(150)]), figure("s1")),
               page(2, heading("Accessories"), paragraph(later), table([bike(i) for i in range(200, 225)])))


def test_ids_unique_deterministic_and_stable_when_a_later_page_changes():
    a = chunk(_sample(), {"s1": cap("s1")}, title="P")
    b = chunk(_sample(), {"s1": cap("s1")}, title="P")
    assert [(c.id, c.text, c.meta) for c in a] == [(c.id, c.text, c.meta) for c in b]
    assert len({c.id for c in a}) == len(a)
    changed = chunk(_sample("Helmets, gloves and locks."), {"s1": cap("s1")}, title="P")
    assert [c.id for c in a] == [c.id for c in changed]
    page1 = [c for c in a if c.meta["page"] == 1]
    assert page1 == [c for c in changed if c.meta["page"] == 1]
    assert all(c.source == SOURCE for c in a)


def test_duplicate_id_raises():
    # Real documents cannot clash (one base per element, a part counter per base), so the guard
    # is proved on drafts built to clash after numbering: "p1:t0" twice -> ":1", ":2"; "p1:t0:1" once.
    def draft(base: str, i: int) -> chunker._Draft:
        return chunker._Draft(base=base, kind="text", section="", title="t", text=str(i),
                              refs=[(1, i)], reads=[((1, i), "code")], box=None)

    with pytest.raises(ValueError, match="duplicate chunk id"):
        chunker._finish(doc(page(1, paragraph("a"))),
                        [draft("p1:t0", 0), draft("p1:t0:1", 1), draft("p1:t0", 2)],
                        Stamps(readers=[EVERYONE]))


def test_entities_only_for_single_valued_columns_mentions_keep_all():
    def mentions(text: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"DimProduct.Category": ["Bikes"] if "Bikes" in text else []}
        out["DimProduct.Model"] = [m for m in ("Mountain-200", "Mountain-100", "Road-150") if m in text]
        out["DimProduct.Model"] += out["DimProduct.Model"][:1]          # a repeat is not a second value
        return out

    d = doc(page(1, heading("Bikes"), paragraph("The Mountain-200 is new."), heading("Bikes"),
                 paragraph("Mountain-200 and Mountain-100 and Road-150.")))
    one, many = chunk(d, title="P", stamps=Stamps(mentions=mentions))
    assert one.entities == {"DimProduct.Category": "Bikes", "DimProduct.Model": "Mountain-200"}
    assert many.entities == {"DimProduct.Category": "Bikes"}
    assert many.meta["mentions"] == {"DimProduct.Category": ["Bikes"],
                                     "DimProduct.Model": ["Mountain-100", "Mountain-200", "Road-150"]}
    assert chunk(d, title="P")[0].entities == {} and chunk(d, title="P")[0].meta["mentions"] == {}


def test_meta_keys_and_box():
    d = doc(page(1, paragraph("Hello.", box=(0.1, 0.2, 0.9, 0.3))))
    [c] = chunk(d, title="P")
    assert c.meta == {"doc": "price-list", "doc_sha": "abc123", "page": 1, "pages": [1], "kind": "text",
                      "section": "", "box": [0.1, 0.2, 0.9, 0.3], "readers": [EVERYONE],
                      "parser": "own@1", "read_by": "code", "confirmed": True, "mentions": {}}


def test_read_by_is_the_weakest_and_confirmed_needs_every_element():
    d = doc(page(1, paragraph("Code text 1."), paragraph("OCR text 2.", read_by="ocr")),
            page(2, paragraph("Model text 3.", read_by="model"), heading("Next"),
                 paragraph("Only OCR 4.", read_by="ocr"), heading("Last"), paragraph("Only code 5.")))
    mixed, ocr, code = chunk(d, title="P")
    assert (mixed.meta["read_by"], mixed.meta["confirmed"]) == ("model", False)
    assert (ocr.meta["read_by"], ocr.meta["confirmed"]) == ("ocr", False)
    assert (code.meta["read_by"], code.meta["confirmed"]) == ("code", True)
    partly = chunk(d, title="P", stamps=Stamps(confirmed={(1, 1)}))[0]
    assert partly.meta["confirmed"] is False                    # (2, 0) still unconfirmed
    allc = chunk(d, title="P", stamps=Stamps(confirmed={(1, 1), (2, 0), (2, 2)}))
    assert [c.meta["confirmed"] for c in allc] == [True, True, True]


def test_readers_default_and_explicit():
    d = doc(page(1, paragraph("x")))
    assert chunk(d, title="P")[0].meta["readers"] == [EVERYONE]
    stamped = chunk(d, title="P", stamps=Stamps(readers=["finance", "sales"]))
    assert stamped[0].meta["readers"] == ["finance", "sales"]


# --- confirmed is counted piece by piece (16 Dec 2026) --------------------------------------

def test_caption_without_a_number_under_a_code_read_heading_with_digits_is_confirmed():
    # The heading "Mountain-200" came from the file's letters: its digits are facts.
    d = doc(page(1, heading("Mountain-200"), figure("s1")))
    c = chunk(d, {"s1": cap("s1")}, title="Catalogue")[0]
    assert (c.meta["read_by"], c.meta["confirmed"], c.meta["section"]) == ("model", True, "Mountain-200")


def test_heading_read_from_pixels_is_a_claim_of_every_chunk_under_it():
    d = doc(page(1, heading("Mountain-200", read_by="ocr"), paragraph("A sturdy bike."), figure("s1"),
                 table([["Frame", "Aluminium"]], ["Part", "Material"])))
    chunks = chunk(d, {"s1": cap("s1")}, title="Catalogue")
    assert [c.meta["confirmed"] for c in chunks] == [False, False, False]
    assert [c.meta["read_by"] for c in chunks] == ["ocr", "model", "ocr"]
    chunks = chunk(d, {"s1": cap("s1")}, title="Catalogue", stamps=Stamps(confirmed={(1, 0)}))
    assert [c.meta["confirmed"] for c in chunks] == [True, True, True]


def test_a_new_heading_at_the_same_level_drops_the_old_headings_claim():
    d = doc(page(1, heading("Sale 2014", read_by="model"), paragraph("Old."),
                 heading("Notes", read_by="model"), paragraph("New.", read_by="model")))
    old, new = chunk(d, title="Flyer")
    assert (old.meta["confirmed"], new.meta["confirmed"]) == (False, True)


def test_only_rows_with_digits_from_pixels_need_confirming():
    d = doc(page(1, table([["Frame", "Aluminium"], ["Weight", "12 kg"]], ["Part", "Value"], read_by="ocr")))
    (c,) = chunk(d, title="Spec")
    assert c.meta["confirmed"] is False
    (c,) = chunk(d, title="Spec", stamps=Stamps(confirmed={(1, 0)}))
    assert c.meta["confirmed"] is True
    d = doc(page(1, table([["Frame", "Aluminium"]], ["Part", "Value"], read_by="ocr")))
    (c,) = chunk(d, title="Spec")
    assert c.meta["confirmed"] is True                 # no digit anywhere: nothing to confirm
