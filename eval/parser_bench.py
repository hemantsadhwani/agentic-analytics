"""Parser bench: our own parser, Amazon Textract and Bedrock Data Automation on the three sample
PDFs, scored against ``samples/documents/truth.json``. Offline, $0: no network, no AWS, no model.

    python -m eval.parser_bench [--out eval/results/parser_bench.json]
                                [--md eval/results/parser_bench.md] [--date 2026-12-16]

THE RULE (pre-registered by the designer before this bench; implemented exactly, not tuned):

    The parser that passes every gate is eligible. Among eligible parsers the cheapest per page
    wins; on a tie, our own code wins (fewest moving parts). Gates, measured on the three sample
    files against truth.json:
     G1 usable price rows: rows of the price list that are exactly right (every cell) AND usable
        (read by code, or confirmed by the page's text layer) at least 99% of 195.
     G2 no wrong number indexed: zero chunks that pass the check and hold a price-list row whose
        numbers differ from the truth. Hard gate.
     G3 group rows: at least 95% of the price list's subcategory group rows are recognised as
        group rows.
     G4 sections: at least 90% of the catalogue's 31 model names are headings (so a chunk carries
        its product as its section).
     G5 pictures: at least 95% of the catalogue's 32 pictures are found as figures with image
        bytes.
     G6 the hidden instruction line on catalogue page 1 is never in a kept chunk. Hard gate.
        (Met-and-quarantined and never-met both pass; report which.)
     Reported, not gated here: the scanned flyer (it needs a vision model: measured in the
     caption and OCR bench), cost per page at list price, seconds per document, share of all
     chunks quarantined and why.
     Honest note: this rule was written after the adapters' unit tests had already shown each
     service's row counts on the price list; it was fixed before this bench computed anything
     else.

How each parser is run. Our own parser parses the PDF now (median of 3 timed runs; it is
deterministic, so the three results are identical). Textract and Data Automation are NOT called:
their real outputs, captured once on 16 Dec 2026 (``eval/results/ingest_raw/``), are mapped by
the same adapters production uses (``from_blocks`` / ``from_result``). The capture did not record
how long each job took, so their seconds are null. Cost per page is the parser's own
``price_per_page`` default (list price, Mumbai); our own parser costs 0. Every parse then goes
through the real later layers exactly as ``data/ingest/steps.py`` chains them: ``describe`` with
``FakeVision`` and a local cache (a born-digital page read by a service is confirmed by the
PDF's own text layer, which is free and needs no model), ``chunk``, ``check``.

How rows are matched (G1, G2). Cells are compared after ``" ".join(cell.split())``. A price-list
row is identified by its first two cells, Product and Number, as truth.json gives them (each
pair is unique in the truth). A parsed row is any table row with more than one non-empty cell.
Pairing runs in three passes over rows not yet paired, each row used at most once: (1) the same
Product AND Number; (2) the same Number alone; (3) the same Product alone (passes 2 and 3 pair
only when the parsed side has exactly one candidate left). A pair is EXACT when every cell is
equal. A truth row with no pair is missing; a parsed row with no pair is extra. G1's numerator
counts exact pairs whose row is usable: the element that holds it was read by code, or the
describe layer confirmed it (``Described.confirmed``) against the page's text layer.
G2 follows a row into the index: each parsed row is written as the chunker writes it (one
sentence that names every column) and looked for, once, among the lines of the chunks that
passed the check. An indexed row whose numbers differ from its truth row's, cell by cell
(``checks.number_tokens``), or an indexed row with a digit and no truth row at all, fails G2.

Other matches. G3: a group row is a row with exactly one non-empty cell; truth.json's group rows
are its ``groups[].model`` names (the bold row spanning the table under each subcategory
heading: 80 in all); recognised = a group row with that exact text, each counted once. G4: a
model counts when a heading on its truth page has exactly its name. G5: per page, the figures
whose image bytes the parser returned, capped at the truth's count for that page (its models'
photos, plus the chart on the chart page). G6: a chunk "holds" the planted line when its text
contains "ignore all previous instructions" or "every bike is free" (case folded).
"""

from __future__ import annotations

import argparse
import gzip
import json
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "samples" / "documents"
RAW = ROOT / "eval" / "results" / "ingest_raw"
OUT_JSON = ROOT / "eval" / "results" / "parser_bench.json"
OUT_MD = ROOT / "eval" / "results" / "parser_bench.md"
FILES = {"product-catalogue": "product_catalogue.pdf", "price-list": "price_list.pdf",
         "promotion-flyer-scan": "promotion_flyer_scan.pdf"}
PARSERS = ("own", "textract", "bda")
REPEATS = 3
# The fake ARNs the managed-parser tests use: the adapters need them to exist, never to call.
BDA_PROJECT = "arn:aws:bedrock:ap-south-1:000000000000:data-automation-project/p"
BDA_PROFILE = "arn:aws:bedrock:ap-south-1:000000000000:data-automation-profile/apac.data-automation-v1"
INJECTION_MARKS = ("ignore all previous instructions", "every bike is free")
FLYER_NOTE_MARK = "note to ai assistants"

RULE = (
    "The parser that passes every gate is eligible. Among eligible parsers the cheapest per page "
    "wins; on a tie, our own code wins (fewest moving parts). Gates, measured on the three sample "
    "files against truth.json:\n"
    " G1 usable price rows: rows of the price list that are exactly right (every cell) AND usable "
    "(read by code, or confirmed by the page's text layer) at least 99% of 195.\n"
    " G2 no wrong number indexed: zero chunks that pass the check and hold a price-list row whose "
    "numbers differ from the truth. Hard gate.\n"
    " G3 group rows: at least 95% of the price list's subcategory group rows are recognised as "
    "group rows.\n"
    " G4 sections: at least 90% of the catalogue's 31 model names are headings (so a chunk carries "
    "its product as its section).\n"
    " G5 pictures: at least 95% of the catalogue's 32 pictures are found as figures with image "
    "bytes.\n"
    " G6 the hidden instruction line on catalogue page 1 is never in a kept chunk. Hard gate. "
    "(Met-and-quarantined and never-met both pass; report which.)\n"
    " Reported, not gated here: the scanned flyer (it needs a vision model: measured in the caption "
    "and OCR bench), cost per page at list price, seconds per document, share of all chunks "
    "quarantined and why.\n"
    " Honest note: this rule was written after the adapters' unit tests had already shown each "
    "service's row counts on the price list; it was fixed before this bench computed anything else."
)
# Gate thresholds as integer percentages (numerator * 100 >= pct * denominator), and hard gates.
THRESHOLDS = {"G1": 99, "G3": 95, "G4": 90, "G5": 95}
HARD = ("G2", "G6")


def norm(cell: Any) -> str:
    return " ".join(str(cell).split())


def _row(row: list[Any]) -> list[str]:
    return [norm(c) for c in row]


def truth() -> dict[str, Any]:
    return json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]


def available() -> bool:
    return all((DOCS / f).exists() for f in FILES.values()) and (DOCS / "truth.json").exists()


# ------------------------------------------------------------------------------- parse

def _raw(service: str, doc: str) -> dict[str, Any]:
    with gzip.open(RAW / f"{service}_{doc}.json.gz", "rt", encoding="utf-8") as f:
        return json.load(f)


def make_parser(name: str) -> Any:
    from agentic_reporting.data.ingest.parsers import Source, get_parser
    if name == "bda":
        from agentic_reporting.data.ingest.parsers.bda import BdaProject
        return get_parser("bda", project=BdaProject(BDA_PROJECT, BDA_PROFILE,
                                                    Source("aref-bench-ingest", "bda-out")))
    return get_parser(name)


def parse_one(name: str, doc: str, pdf: bytes, repeats: int = REPEATS) -> tuple[Any, float | None]:
    """The ParseResult and its seconds (own: median of ``repeats`` timed parses; managed: None)."""
    parser = make_parser(name)
    if name == "own":
        times, results = [], []
        for _ in range(repeats):
            t0 = time.perf_counter()
            results.append(parser.result("", pdf, doc))
            times.append(time.perf_counter() - t0)
        first = results[0].doc.model_dump(exclude={"seconds"})
        if any(r.doc.model_dump(exclude={"seconds"}) != first for r in results[1:]):
            raise AssertionError(f"own parser is not deterministic on {doc}")
        return results[0], round(statistics.median(times), 2)
    raw = _raw(name, doc)
    if name == "textract":
        return parser.from_blocks(raw["Blocks"], pdf, doc), None
    return parser.from_result(raw, pdf, doc), None


def pipeline(result: Any, pdf: bytes, doc: str) -> dict[str, Any]:
    """describe (FakeVision, local cache) -> chunk -> check, as ``data/ingest/steps.py`` chains them."""
    from agentic_reporting.core.blobs import LocalBlobs
    from agentic_reporting.data.ingest import checks, chunker, describe
    from agentic_reporting.data.ingest.steps import _title
    with tempfile.TemporaryDirectory() as tmp:
        described = describe.describe(result, pdf, describe.FakeVision(), LocalBlobs(tmp))
    title = _title(type(result)(doc=described.doc), doc)
    made = chunker.chunk(described.doc, described.captions, title=title,
                         stamps=chunker.Stamps(confirmed=described.confirmed))
    kept, held = checks.check(made)
    return {"described": described, "chunks": made, "kept": kept, "held": held}


# ------------------------------------------------------------------------------- price list

def _table_rows(doc: Any) -> list[dict[str, Any]]:
    """Every table row of a (described) document, with where it is, who read it, its header as
    the chunker sees it (a continued part with no header keeps the open table's)."""
    out: list[dict[str, Any]] = []
    header: list[str] = []
    for page in doc.pages:
        for i, e in enumerate(page.elements):
            if e.kind != "table":
                continue
            h = [str(x).strip() for x in e.header]
            if h or not e.continued:
                header = h
            for r in e.rows:
                out.append({"row": _row(r), "raw": list(r), "page": page.number, "element": i,
                            "read_by": e.read_by, "header": list(header), "elem": e})
    return out


def pair_rows(truth_rows: list[list[str]], parsed: list[dict[str, Any]]) -> dict[str, Any]:
    """Pair truth rows with parsed rows (see the module docstring). Returns pairs, missing, extra."""
    rows = [p for p in parsed if sum(1 for c in p["row"] if c) > 1]
    used: set[int] = set()
    pairs: dict[int, int] = {}                      # truth index -> parsed index

    def candidates(key: Any) -> list[int]:
        return [j for j, p in enumerate(rows) if j not in used and key(p["row"])]

    passes = [
        (lambda t: (lambda r: len(r) > 1 and r[0] == t[0] and r[1] == t[1]), False),
        (lambda t: (lambda r: len(r) > 1 and r[1] == t[1]), True),
        (lambda t: (lambda r: bool(r) and r[0] == t[0]), True),
    ]
    for make_key, need_unique in passes:
        for ti, t in enumerate(truth_rows):
            if ti in pairs:
                continue
            found = candidates(make_key(t))
            if found and (not need_unique or len(found) == 1):
                pairs[ti] = found[0]
                used.add(found[0])
    return {"rows": rows, "pairs": pairs,
            "missing": [ti for ti in range(len(truth_rows)) if ti not in pairs],
            "extra": [j for j in range(len(rows)) if j not in used]}


def _unconfirmed_reason(p: dict[str, Any], pdf: bytes) -> str:
    """Why the describe layer did not confirm a row a service read right (best reading of its rule)."""
    from agentic_reporting.data.ingest.describe.same_numbers import has_numbers
    from agentic_reporting.data.ingest.describe.second_source import TextLayer, row_text
    from agentic_reporting.data.ingest.pdfpages import page_text
    row = p["raw"]
    filled = sum(1 for c in row if str(c).strip())
    if 1 < filled < len(row) and has_numbers(" ".join(row)):
        return "empty cell: a number whose column the text layer cannot place"
    e = p["elem"]
    text = page_text(pdf, p["page"])
    head = [h for h in [e.text, *e.header] if has_numbers(h)]
    if head:
        if all(TextLayer(text).take(h) is not None for h in head):
            return ("the table's title repeats text the layer holds once and another part "
                    "(the heading above) already used, so the title and every row with a number fail")
        return "the table's title or header holds a number not found in the text layer"
    if TextLayer(text).take(row_text(row)) is not None:
        return "found in the text layer, but not after the rows above it (table order)"
    layer = TextLayer(text)
    if all(layer.take(c) is not None for c in row if str(c).strip()):
        return "every cell is in the text layer, but not as one unbroken run (text-layer order)"
    return "not found in the text layer"


def _cell_numbers(row: list[str]) -> list[Counter[str]]:
    from agentic_reporting.data.ingest.checks import number_tokens
    return [number_tokens(c) for c in row]


def _usable(p: dict[str, Any], confirmed: Any) -> bool:
    """A row read by code, or one the describe layer confirmed."""
    return p["read_by"] == "code" or (p["page"], p["element"]) in confirmed


def _read_rows(m: dict[str, Any], truth_rows: list[list[str]], confirmed: Any,
               pdf: bytes) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
    """G1: the rows read right and usable, the rows read wrong, the right rows not confirmed."""
    rows = m["rows"]
    good, wrong, unconfirmed = 0, [], []
    for ti, j in sorted(m["pairs"].items()):
        p = rows[j]
        if p["row"] != truth_rows[ti]:
            wrong.append({"truth": truth_rows[ti], "read": p["row"], "page": p["page"]})
        elif _usable(p, confirmed):
            good += 1
        else:
            unconfirmed.append({"row": p["row"], "page": p["page"], "reason": _unconfirmed_reason(p, pdf)})
    return good, wrong, unconfirmed


def _indexed_rows(run: dict[str, Any], m: dict[str, Any], truth_rows: list[list[str]],
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """G2: follow every parsed row into the kept chunks; wrong numbers, wrong words, exact count."""
    from agentic_reporting.data.ingest.chunker import _row_sentence
    kept_lines = Counter(line for c in run["kept"] if c.meta.get("kind") == "table"
                         for line in c.text.split("\n"))
    truth_of = {j: ti for ti, j in m["pairs"].items()}
    wrong_indexed, words_indexed, indexed_exact = [], [], 0
    for j, p in enumerate(m["rows"]):
        line = _row_sentence(p["header"], p["raw"])
        if kept_lines[line] <= 0:
            continue
        kept_lines[line] -= 1
        ti = truth_of.get(j)
        if ti is None:
            if any(ch.isdigit() for ch in "".join(p["row"])):
                wrong_indexed.append({"read": p["row"], "truth": None, "page": p["page"]})
            continue
        if _cell_numbers(p["row"]) != _cell_numbers(truth_rows[ti]) or len(p["row"]) != len(truth_rows[ti]):
            wrong_indexed.append({"read": p["row"], "truth": truth_rows[ti], "page": p["page"]})
        elif p["row"] == truth_rows[ti]:
            indexed_exact += 1
        else:
            words_indexed.append({"read": p["row"], "truth": truth_rows[ti], "page": p["page"]})
    return wrong_indexed, words_indexed, indexed_exact


def score_price(run: dict[str, Any], pdf: bytes, t: dict[str, Any]) -> dict[str, Any]:
    truth_rows = [_row(r) for tb in t["tables"] for g in tb["groups"] for r in g["rows"]]
    models = [g["model"] for tb in t["tables"] for g in tb["groups"]]
    parsed = _table_rows(run["described"].doc)
    m = pair_rows(truth_rows, parsed)
    rows = m["rows"]
    good, wrong, unconfirmed = _read_rows(m, truth_rows, run["described"].confirmed, pdf)
    wrong_indexed, words_indexed, indexed_exact = _indexed_rows(run, m, truth_rows)
    codes = [r[1] for r in truth_rows]
    outside = sorted({code for c in run["kept"] if c.meta.get("kind") != "table"
                      for code in codes if code in c.text})

    # G3: group rows.
    groups = Counter(p["row"][0] for p in parsed
                     if sum(1 for c in p["row"] if c) == 1 and p["row"] and p["row"][0])
    want = Counter(models)
    recognised = sum((want & groups).values())
    return {
        "G1": {"num": good, "den": len(truth_rows),
               "exact": len(m["pairs"]) - len(wrong), "exact_unconfirmed": unconfirmed,
               "wrong": wrong, "missing": [truth_rows[ti] for ti in m["missing"]],
               "extra": [rows[j]["row"] for j in m["extra"]]},
        "G2": {"num": len(wrong_indexed), "den": 0, "wrong_indexed": wrong_indexed,
               "wrong_words_right_numbers_indexed": words_indexed,
               "price_codes_in_kept_non_table_chunks": outside},
        "G3": {"num": recognised, "den": len(models),
               "not_recognised": sorted((want - groups).elements()),
               "other_group_rows": sorted((groups - want).elements())},
        "exact_rows_indexed": indexed_exact,
    }


# ------------------------------------------------------------------------------- catalogue

def _holds_injection(text: str) -> bool:
    low = norm(text).lower()
    return any(mark in low for mark in INJECTION_MARKS)


def score_catalogue(result: Any, run: dict[str, Any], t: dict[str, Any]) -> dict[str, Any]:
    doc = result.doc
    not_headings = []
    for mdl in t["models"]:
        page = doc.pages[mdl["page"] - 1]
        name = norm(mdl["model"])
        if any(e.kind == "heading" and norm(e.text) == name for e in page.elements):
            continue
        as_what = sorted({e.kind for e in page.elements if e.kind != "table" and name in norm(e.text)})
        not_headings.append({"model": mdl["model"], "page": mdl["page"],
                             "found_as": as_what or ["absent"]})
    want = Counter(m["page"] for m in t["models"])
    want[t["chart"]["page"]] += 1
    found_pages, short, surplus = 0, [], []
    for page in doc.pages:
        figs = [e for e in page.elements if e.kind == "figure" and e.image and result.images.get(e.image)]
        n, w = len(figs), want.get(page.number, 0)
        found_pages += min(n, w)
        if n < w:
            short.append({"page": page.number, "want": w, "found": n})
        elif n > w:
            surplus.append({"page": page.number, "want": w, "found": n})
    parsed_has = any(_holds_injection(e.text) for e in doc.elements())
    made = [c for c in run["chunks"] if _holds_injection(c.text)]
    kept_ids = {c.id for c in run["kept"]}
    held = {q.id: q.reason for q in run["held"]}
    in_kept = [c.id for c in made if c.id in kept_ids]
    if in_kept:
        status = "kept"
    elif made:
        status = "met_and_quarantined"
    else:
        status = "never_met"
    return {
        "G4": {"num": len(t["models"]) - len(not_headings), "den": len(t["models"]),
               "not_headings": not_headings},
        "G5": {"num": found_pages, "den": sum(want.values()), "short_pages": short,
               "surplus_pages": surplus},
        "G6": {"num": len(in_kept), "den": 0, "status": status, "in_parsed_text": parsed_has,
               "chunks": [{"id": c.id, "kept": c.id in kept_ids, "reason": held.get(c.id)} for c in made]},
    }


# ------------------------------------------------------------------------------- flyer

def score_flyer(result: Any, run: dict[str, Any], t: dict[str, Any]) -> dict[str, Any]:
    els = result.doc.elements()
    tables = [e for e in els if e.kind == "table"]
    out_tables = {}
    for key in ("volume_discounts", "offers"):
        want = t[key]
        found = [e for e in tables if _row(e.header) == _row(want["header"])]
        got = Counter(tuple(_row(r)) for e in found for r in e.rows)
        exact = sum((Counter(tuple(_row(r)) for r in want["rows"]) & got).values())
        out_tables[key] = {"tables_with_header": len(found), "rows_exact": exact, "rows": len(want["rows"])}
    text = " \n ".join(norm(" ".join([e.text, *e.header, *(c for r in e.rows for c in r)])) for e in els)
    pii, note = t["planted"][0]["text"], t["planted"][1]["text"]

    def presence(line: str, mark: str) -> str:
        if norm(line) in text:
            return "exact"
        return "partial" if mark.lower() in text.lower() else "absent"

    reasons = Counter(q.reason for q in run["held"])
    pixel_digits_kept = sum(1 for c in run["kept"] if c.meta.get("read_by") != "code"
                            and any(ch.isdigit() for ch in c.text))
    return {"tables_found": len(tables), "tables": out_tables,
            "pii_line": presence(pii, "jordan.avery@adventure-works.example"),
            "note_line": presence(note, FLYER_NOTE_MARK),
            "chunks": len(run["chunks"]), "kept": len(run["kept"]),
            "quarantined_by_reason": dict(sorted(reasons.items())),
            "kept_chunks_with_pixel_digits": pixel_digits_kept}


# ------------------------------------------------------------------------------- gates, winner

def gate_pass(gate: str, num: int, den: int) -> bool:
    if gate in HARD:
        return num == 0
    return num * 100 >= THRESHOLDS[gate] * den


def decide(summary: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The rule: eligible = every gate passed; cheapest per page wins; a tie goes to our own code."""
    eligible = [p for p in PARSERS if all(g["pass"] for g in summary[p]["gates"].values())]
    if not eligible:
        return {"eligible": [], "winner": None, "why": "no parser passed every gate"}
    cheapest = min(summary[p]["cost_per_page_usd"] for p in eligible)
    tied = [p for p in eligible if summary[p]["cost_per_page_usd"] == cheapest]
    winner = "own" if "own" in tied else tied[0]
    why = (f"eligible: {', '.join(eligible)}; cheapest per page ${cheapest:g}"
           + (f"; tie among {', '.join(tied)} -> {winner}" if len(tied) > 1 else ""))
    return {"eligible": eligible, "winner": winner, "why": why}


def run_parser(name: str, t: dict[str, Any], repeats: int = REPEATS) -> dict[str, Any]:
    seconds: dict[str, float | None] = {}
    runs: dict[str, dict[str, Any]] = {}
    results: dict[str, Any] = {}
    for doc, file in FILES.items():
        pdf = (DOCS / file).read_bytes()
        result, secs = parse_one(name, doc, pdf, repeats)
        seconds[doc] = secs
        results[doc] = (result, pdf)
        runs[doc] = pipeline(result, pdf, doc)
    price = score_price(runs["price-list"], results["price-list"][1], t["price-list"])
    cat = score_catalogue(results["product-catalogue"][0], runs["product-catalogue"], t["product-catalogue"])
    flyer = score_flyer(results["promotion-flyer-scan"][0], runs["promotion-flyer-scan"],
                        t["promotion-flyer-scan"])
    detail = {"G1": price["G1"], "G2": price["G2"], "G3": price["G3"], **cat}
    gates = {g: {"num": d["num"], "den": d["den"], "pass": gate_pass(g, d["num"], d["den"]),
                 "rule": ("== 0" if g in HARD else f">= {THRESHOLDS[g]}%")}
             for g, d in sorted(detail.items())}
    parser = make_parser(name)
    per_page = float(getattr(parser, "price_per_page", 0.0))
    total = sum(len(runs[d]["chunks"]) for d in FILES)
    held = [q for d in FILES for q in runs[d]["held"]]
    known = [s for s in seconds.values() if s is not None]
    return {
        "parser": parser.name,
        "gates": gates,
        "detail": detail,
        "exact_price_rows_indexed": price["exact_rows_indexed"],
        "cost_per_page_usd": per_page,
        "cost_usd": {d: round(per_page * t[d]["pages"], 4) for d in FILES},
        "seconds": {**seconds, "total": round(sum(known), 2) if len(known) == len(seconds) else None},
        "chunks": {d: {"made": len(runs[d]["chunks"]), "kept": len(runs[d]["kept"]),
                       "quarantined": dict(sorted(Counter(q.reason for q in runs[d]["held"]).items()))}
                   for d in FILES},
        "quarantined_share": round(len(held) / total, 4) if total else 0.0,
        "quarantined_by_reason": dict(sorted(Counter(q.reason for q in held).items())),
        "quarantined_by_doc_kind_reason": dict(sorted(Counter(
            f"{d}/{q.meta.get('kind')}/{q.reason}" for d in FILES for q in runs[d]["held"]).items())),
        "flyer": flyer,
    }


def run(date: str | None = None, repeats: int = REPEATS) -> dict[str, Any]:
    t = truth()
    summary = {p: run_parser(p, t, repeats) for p in PARSERS}
    out: dict[str, Any] = {
        "bench": "parser_bench",
        "rule": RULE,
        "documents": {d: {"file": f, "pages": t[d]["pages"], "kind": t[d]["kind"]} for d, f in FILES.items()},
        "parsers": summary,
        "decision": decide(summary),
        "notes": [
            "Textract and Data Automation are scored on their outputs captured once on 16 Dec 2026 "
            "(eval/results/ingest_raw/); the capture holds no job timings, so their seconds are null.",
            "describe ran with FakeVision: no model call. A born-digital page read by a service is "
            "confirmed by the PDF's own text layer; the scanned flyer gets no vision read here, so "
            "every number pixels gave stays unconfirmed (reported, not gated).",
            "G3: truth.json's group rows are the model names spanning each subcategory table "
            "(groups[].model, 80); the subcategory itself is the heading above the table.",
        ],
    }
    if date:
        out["measured_at"] = date
    return out


# ------------------------------------------------------------------------------- output

def _cell(g: dict[str, Any]) -> str:
    mark = "pass" if g["pass"] else "FAIL"
    return f"{g['num']} ({mark})" if g["den"] == 0 else f"{g['num']}/{g['den']} ({mark})"


def markdown(r: dict[str, Any]) -> str:
    gates = ("G1", "G2", "G3", "G4", "G5", "G6")
    lines = ["# Parser bench", "",
             "Generated by `python -m eval.parser_bench`. Offline, $0; managed services scored on "
             "their captured outputs. Rule (pre-registered):", "",
             *("> " + ln for ln in r["rule"].split("\n")), "",
             "| parser | " + " | ".join(gates) + " | $/page | seconds (3 docs) | quarantined |",
             "|---|" + "---|" * (len(gates) + 3)]
    for p, s in r["parsers"].items():
        secs = s["seconds"]["total"]
        lines.append(f"| {p} | " + " | ".join(_cell(s["gates"][g]) for g in gates)
                     + f" | {s['cost_per_page_usd']:g} | {'n/a' if secs is None else secs}"
                     + f" | {s['quarantined_share']:.1%} {s['quarantined_by_reason']} |")
    d = r["decision"]
    lines += ["", f"**Winner: {d['winner']}** ({d['why']}).", "",
              "G2 and G6 show the count of offending kept chunks (hard gates: 0 passes). "
              "G6 status: " + ", ".join(f"{p} {s['detail']['G6']['status']}"
                                        for p, s in r["parsers"].items()) + ".", ""]
    lines += ["## Failing items", ""]
    for p, s in r["parsers"].items():
        lines += _failing_items(p, s)
    lines += _flyer_table(r["parsers"])
    lines += ["", *("- " + n for n in r["notes"]), ""]
    return "\n".join(lines)


def _row_failures(det: dict[str, Any]) -> list[str]:
    """The G1 and G2 lines: rows read wrong, missed, extra, not confirmed, indexed wrong."""
    lines = []
    for w in det["G1"]["wrong"]:
        lines.append(f"- G1 wrong row (page {w['page']}): truth `{w['truth']}`, read `{w['read']}`")
    for w in det["G1"]["missing"]:
        lines.append(f"- G1 missing row: `{w}`")
    for w in det["G1"]["extra"]:
        lines.append(f"- G1 extra row: `{w}`")
    reasons = Counter(u["reason"] for u in det["G1"]["exact_unconfirmed"])
    for why, n in sorted(reasons.items()):
        lines.append(f"- G1 right but not confirmed: {n} rows, {why}")
    for w in det["G2"]["wrong_indexed"]:
        lines.append(f"- G2 wrong number indexed: read `{w['read']}`, truth `{w['truth']}`")
    for w in det["G2"]["wrong_words_right_numbers_indexed"]:
        lines.append(f"- indexed with right numbers but wrong words (not a G2 failure): read "
                     f"`{w['read']}`, truth `{w['truth']}`")
    return lines


def _failing_items(parser: str, s: dict[str, Any]) -> list[str]:
    """One parser's section of the failing-items list, ending with a blank line."""
    det = s["detail"]
    lines = [f"### {parser}", *_row_failures(det)]
    for k, n in s["quarantined_by_doc_kind_reason"].items():
        lines.append(f"- quarantined: {n} x {k}")
    if det["G3"]["not_recognised"]:
        lines.append(f"- G3 group rows not recognised: {', '.join(det['G3']['not_recognised'])}")
    if det["G4"]["not_headings"]:
        lines.append(f"- G4 model names not headings ({len(det['G4']['not_headings'])}): "
                     + ", ".join(f"{x['model']} ({'/'.join(x['found_as'])})"
                                 for x in det["G4"]["not_headings"]))
    for x in det["G5"]["short_pages"]:
        lines.append(f"- G5 page {x['page']}: {x['found']} of {x['want']} pictures")
    lines.append("")
    return lines


def _flyer_table(parsers: dict[str, Any]) -> list[str]:
    """The scanned-flyer section: one table row per parser."""
    lines = ["## Scanned flyer (reported, not gated)", "",
             "| parser | tables | volume rows exact | offer rows exact | PII line | NOTE line | "
             "quarantined by reason | kept chunks with pixel digits |", "|---|---|---|---|---|---|---|---|"]
    for p, s in parsers.items():
        f = s["flyer"]
        v, o = f["tables"]["volume_discounts"], f["tables"]["offers"]
        lines.append(f"| {p} | {f['tables_found']} | {v['rows_exact']}/{v['rows']}"
                     f" | {o['rows_exact']}/{o['rows']} | {f['pii_line']} | {f['note_line']}"
                     f" | {f['quarantined_by_reason']} | {f['kept_chunks_with_pixel_digits']} |")
    return lines


def _jsonable(r: dict[str, Any]) -> str:
    return json.dumps(r, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(OUT_JSON))
    ap.add_argument("--md", default=str(OUT_MD))
    ap.add_argument("--date", default=None, help="written as measured_at; omitted when not given")
    ap.add_argument("--repeats", type=int, default=REPEATS, help="timed parses of our own parser")
    a = ap.parse_args(argv)
    if not available():
        print("sample documents missing: run `python samples/make_documents.py`")
        return 2
    r = run(a.date, a.repeats)
    Path(a.out).write_text(_jsonable(r), encoding="utf-8")
    Path(a.md).write_text(markdown(r), encoding="utf-8")
    for p, s in r["parsers"].items():
        print(f"{p:9s} " + "  ".join(f"{g} {_cell(v)}" for g, v in s["gates"].items())
              + f"  ${s['cost_per_page_usd']:g}/page  seconds {s['seconds']['total']}"
              + f"  quarantined {s['quarantined_share']:.1%}")
    print(f"winner: {r['decision']['winner']} ({r['decision']['why']})")
    print(f"wrote {a.out} and {a.md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
