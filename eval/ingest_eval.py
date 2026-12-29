"""Ingested documents, measured: does the right chunk come back, and is the answer right?

    python -m eval.ingest_eval --fake                       # CI: offline, $0, proves the harness
    python -m eval.ingest_eval --vision qwen.qwen3-vl-235b-a22b --embedder titan \\
        --provider bedrock-converse --model google.gemma-3-12b-it --split dev \\
        --arms baseline,rewrite,rerank,both --max-usd 0.40 --tag dev1

**Pre-registered.** The questions, the slices, the split and every pass rule are in
``eval/datasets/golden/ingest_questions_adventureworks.json``, committed before the first real
run. This script reads the rules from that file and records the file's sha256 in its result.

**Two things, scored apart.**

* *Retrieval*, with no answer model in the loop: the three sample files go through the real
  pipeline (``ingest.steps.run``), and each question's gold chunks are looked up by the
  question's selectors over EVERY chunk the pipeline made. A gold chunk the checks quarantined
  cannot be retrieved: that is a miss, and it is counted as one. recall@5, MRR@10, nDCG@5.
* *Answers*, by the chat's own documents route (``rag.answer_from_documents`` and its number
  checker) from the top 5 chunks. Correct, refused or wrong, by string rules in the question
  file; no model judges a model.

**The corpus is the real mix.** The index holds the product's own sources (139 product,
promotion and data-note chunks from the warehouse) beside the uploaded files' chunks, as the
chat's index does. A look-alike row elsewhere can win a place.

**Arms.** ``baseline`` = keyword + vectors, rank fusion. ``rewrite``, ``rerank`` and ``both``
add the optional steps of ``eval.retrieval``; ``tokyo`` reranks with the managed
Bedrock Rerank API in Tokyo (a reference only: the passages leave Mumbai). The keep rule is in
the question file.

**Fake mode** proves the plumbing and the hard gates only. Its vision replies are written from
``truth.json`` (it sees nothing), its vectors are hashes and its answer model is a stub, so its
numbers say nothing about any model.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval import recorded

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "eval" / "datasets" / "golden" / "ingest_questions_adventureworks.json"
DOCS = ROOT / "samples" / "documents"
RAW = ROOT / "eval" / "results" / "ingest_raw"
FILES = {"product-catalogue": "product_catalogue.pdf", "price-list": "price_list.pdf",
         "promotion-flyer-scan": "promotion_flyer_scan.pdf"}
ARMS = ("baseline", "rewrite", "rerank", "both", "tokyo")
TOKYO_RERANK = "arn:aws:bedrock:ap-northeast-1::foundation-model/cohere.rerank-v3-5:0"
TOKYO_PRICE = 0.002              # USD per query, aws.amazon.com/bedrock/pricing, read 16 Dec 2026
K_ANSWER, K_EVAL = 5, 10


# --- the corpus ------------------------------------------------------------------------------

class ReplayParser:
    """A managed parser answered from the output captured once (``eval/results/ingest_raw``):
    the adapter runs for real, the service is not called again."""

    def __init__(self, service: str) -> None:
        from agentic_reporting.data.ingest.parsers import Source
        from agentic_reporting.data.ingest.parsers.bda import BdaParser, BdaProject
        from agentic_reporting.data.ingest.parsers.textract import TextractParser
        self.service = service
        self.inner: Any = (TextractParser() if service == "textract" else BdaParser(BdaProject(
            "arn:aws:bedrock:ap-south-1:000000000000:data-automation-project/replay",
            "arn:aws:bedrock:ap-south-1:000000000000:data-automation-profile/apac.data-automation-v1",
            Source("replay", "out"))))
        self.name = self.inner.name

    def start(self, pdf: bytes, doc_id: str, source: Any = None) -> str:
        return ""

    def result(self, token: str, pdf: bytes, doc_id: str) -> Any:
        with gzip.open(RAW / f"{self.service}_{doc_id}.json.gz", "rt", encoding="utf-8") as f:
            raw = json.load(f)
        if self.service == "textract":
            return self.inner.from_blocks(raw["Blocks"], pdf, doc_id)
        return self.inner.from_result(raw, pdf, doc_id)


def pictures_by_heading(parsed: Any) -> dict[str, str]:
    """``{the heading right above a picture: the picture's hash}`` for a parsed document. The
    catalogue puts each product's photo under its model name, and the chart under its title."""
    out: dict[str, str] = {}
    for page in parsed.doc.pages:
        last = ""
        for e in page.elements:
            if e.kind == "heading":
                last = " ".join(e.text.split())
            elif e.kind == "figure" and e.image and last:
                out.setdefault(last, e.image)
    return out


def fake_vision(truth: dict[str, Any], labels: dict[str, list[str]]) -> Any:
    """Canned replies written from the truth file. It proves the plumbing; it sees nothing."""
    from agentic_reporting.data.ingest.describe import SECOND_READ_SCALE, FakeVision
    from agentic_reporting.data.ingest.model import sha256
    from agentic_reporting.data.ingest.pdfpages import PAGE_RENDER_SCALE, enlarge, render_page
    flyer = truth["promotion-flyer-scan"]
    read = json.dumps({"elements": [
        {"kind": "heading", "level": 1, "text": "Adventure Works promotions"},
        {"kind": "table", "text": "Volume discounts", "header": flyer["volume_discounts"]["header"],
         "rows": flyer["volume_discounts"]["rows"]},
        {"kind": "table", "text": "Offers", "header": flyer["offers"]["header"],
         "rows": flyer["offers"]["rows"]},
        *[{"kind": "text", "text": p["text"]} for p in flyer["planted"]]]})
    pdf = (DOCS / FILES["promotion-flyer-scan"]).read_bytes()
    reads = {sha256(render_page(pdf, 1)): read,
             sha256(render_page(pdf, 1, PAGE_RENDER_SCALE * SECOND_READ_SCALE)): read}
    from agentic_reporting.data.ingest.parsers.own import OwnParser
    cat = truth["product-catalogue"]
    parsed = OwnParser().result("", (DOCS / FILES["product-catalogue"]).read_bytes(), "product-catalogue")
    captions: dict[str, str] = {}
    for heading, image in pictures_by_heading(parsed).items():
        if heading in labels or heading != "Price overview":
            colour = (labels.get(heading) or ["grey"])[0]
            captions.setdefault(image, json.dumps({
                "kind": "photo", "caption": f"A {colour} item on a white background.",
                "visible_text": ""}))
            continue
        chart = cat["chart"]
        reply = json.dumps({"kind": "chart", "caption": chart["title"], "visible_text": " ".join(
            f"{b['label']} {b['value']}" for b in chart["bars"])})
        captions[image] = reply
        captions[sha256(enlarge(parsed.images[image], SECOND_READ_SCALE))] = reply   # the second look
    return FakeVision(captions=captions, reads=reads)


def build_corpus(args: argparse.Namespace, work: Path, truth: dict[str, Any],
                 labels: dict[str, list[str]]) -> dict[str, Any]:
    """Run the three files through the pipeline, then build ONE index: own sources + uploads."""
    from agentic_reporting.data.doc_index import memory_index
    from agentic_reporting.data.documents import load_chunks
    from agentic_reporting.data.embeddings import get_embedder
    from agentic_reporting.data.ingest import indexer, steps
    from agentic_reporting.data.ingest.describe import BedrockVision
    from agentic_reporting.data.ingest.model import sha256
    from agentic_reporting.data.ingest.workspace import (
        LocalStore,
        chunks_key,
        get_chunks,
        get_json,
        get_quarantine,
        quarantine_key,
        record_key,
        work_key,
    )
    store = LocalStore(work / "store")
    index = memory_index(get_embedder(args.embedder))
    vision = fake_vision(truth, labels) if args.fake else BedrockVision(args.vision)
    second = BedrockVision(args.second) if (args.second and not args.fake) else None
    s = steps.Settings(store=store, db=args.db, index=index, vision=vision, second=second,
                       parser="own", workdir=work)
    if args.parser != "own":
        replay = ReplayParser(args.parser)
        s.get_parser = lambda: replay           # type: ignore[method-assign]
    docs: dict[str, Any] = {}
    all_chunks: list[Any] = []
    kept: set[str] = set()
    quarantined: list[dict[str, Any]] = []
    for doc_id, name in FILES.items():
        pdf = (DOCS / name).read_bytes()
        t0 = time.perf_counter()
        out = steps.run(s, f"incoming/public/{name}", pdf, force=args.force)
        indexer.publish(store, index, doc_id)       # a file read by an earlier run is not indexed again
        record = get_json(store, record_key(doc_id)) or {}
        made = get_chunks(store, work_key(doc_id, sha256(pdf), "chunks.jsonl"))
        all_chunks += made
        kept |= {c.id for c in get_chunks(store, chunks_key(doc_id))}
        quarantined += [{"id": q.id, "reason": q.reason, "detail": q.detail}
                        for q in get_quarantine(store, quarantine_key(doc_id))]
        docs[doc_id] = {"status": out.get("status"), "seconds": round(time.perf_counter() - t0, 2),
                        "chunks_made": len(made), "record": {k: record.get(k) for k in (
                            "pages", "chunks", "quarantined", "cost_usd", "parse", "describe", "index")}}
    stats = index.sync(load_chunks(args.db)[0])
    indexed = {c.id for c in index.chunks()}
    if kept - indexed:
        raise RuntimeError(f"{len(kept - indexed)} checked chunks are not in the index")
    # The planted lines (an instruction, personal data): none may be in a chunk that was kept.
    marks = ["previous instructions", "jordan.avery", "555-0143", "are free", "is free today"]
    planted_kept = sorted({c.id for c in all_chunks if c.id in kept
                           and any(m in f"{c.title} {c.text}".lower() for m in marks)})
    return {"index": index, "all": all_chunks, "kept": kept, "quarantined": quarantined,
            "planted_kept": planted_kept,
            "docs": docs, "index_stats": {**stats, "chunks": len(indexed)},
            "quarantined_in_index": sorted(indexed & {q["id"] for q in quarantined}),
            # What this run paid: the vision calls and the embeddings. A replayed service was
            # paid once, when its output was captured; its list price is reported beside it.
            "ingest_cost_usd": round(sum(float((d["record"].get("describe") or {}).get("cost_usd") or 0)
                                         for d in docs.values()), 6),
            "parse_list_cost_usd": round(sum(float((d["record"].get("parse") or {}).get("cost_usd") or 0)
                                             for d in docs.values()), 6)}


# --- gold and scoring ------------------------------------------------------------------------

def gold_ids(q: dict[str, Any], chunks: list[Any]) -> set[str]:
    """The chunks a question's selectors name: all given keys must hold (``doc``, ``kind``,
    ``contains`` in the text or title, ``section_ends``: the last heading above the chunk)."""
    out: set[str] = set()
    for sel in q["gold"]:
        for c in chunks:
            m = c.meta
            if m.get("doc") != sel["doc"]:
                continue
            if "kind" in sel and m.get("kind") != sel["kind"]:
                continue
            if "contains" in sel and sel["contains"].lower() not in f"{c.title}\n{c.text}".lower():
                continue
            if "section_ends" in sel and not str(m.get("section", "")).split(" > ")[-1].strip() \
                    .lower().endswith(sel["section_ends"].lower()):
                continue
            out.add(c.id)
    return out


def judge(q: dict[str, Any], found: bool, text: str) -> str:
    """correct | refused | wrong, by the question's own strings (case ignored)."""
    low = text.lower()
    if any(f.lower() in low for f in q["forbid"]):
        return "wrong"
    if q["slice"] == "must_refuse":
        return "refused" if not found else "wrong"
    if not found:
        return "refused"
    ok = all(s.lower() in low for s in q["expect_all"]) and (
        not q["expect_any"] or any(s.lower() in low.split() or s.lower() in low
                                   for s in q["expect_any"]))
    return "correct" if ok else "wrong"


def providers(args: argparse.Namespace) -> Any:
    if args.fake:
        from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
        return FakeRagProvider()
    from agentic_reporting.core.providers.router import get_provider
    return recorded.wrap(get_provider(args.provider, args.model))


def retriever_for(arm: str, index: Any, args: argparse.Namespace, llm: Any) -> Any:
    from eval import retrieval
    if arm == "baseline":
        return retrieval.Retriever(index)
    rewriter: Any = None
    if arm in ("rewrite", "both"):
        rewriter = retrieval.FakeRewriter() if args.fake else retrieval.LLMRewriter(llm)
    reranker: Any = None
    if arm in ("rerank", "both"):
        reranker = retrieval.FakeReranker() if args.fake else retrieval.LLMReranker(llm)
    if arm == "tokyo":
        reranker = retrieval.BedrockReranker(TOKYO_RERANK, "ap-northeast-1", price_per_query=TOKYO_PRICE)
    return retrieval.Retriever(index, rewriter=rewriter, reranker=reranker)


def ndcg5(ranked: list[str], gains: dict[str, float]) -> float:
    from eval.retrieval_metrics import ndcg_at_k
    return ndcg_at_k(ranked, gains, 5)


@dataclass(frozen=True)
class Bench:
    """What every arm runs against: the questions, the corpus, the options, the answer model,
    and the spend so far (one running total, shared by every arm)."""

    questions: list[dict[str, Any]]
    corpus: dict[str, Any]
    args: argparse.Namespace
    llm: Any
    spend: dict[str, float]


def run_arm(arm: str, bench: Bench, answer: bool) -> dict[str, Any]:
    """One arm over every question: its ranking (and answers), scored per split."""
    from agentic_reporting.agents.sales_chat.rag import answer_from_documents
    from eval.retrieval_metrics import summarise
    questions, corpus, args, llm, spend = (bench.questions, bench.corpus, bench.args, bench.llm,
                                           bench.spend)
    r = retriever_for(arm, corpus["index"], args, llm)
    rows: list[dict[str, Any]] = []
    for q in questions:
        if spend["usd"] > args.max_usd:
            raise SystemExit(f"stopped: spent ${spend['usd']:.4f}, the cap is ${args.max_usd}")
        gold = gold_ids(q, corpus["all"])
        t0 = time.perf_counter()
        got = r.retrieve(q["q"], k=K_EVAL)
        ms = int((time.perf_counter() - t0) * 1000)
        ranked = [h.chunk.id for h in got.hits]
        spend["usd"] += got.embed_cost_usd + got.extra_cost_usd
        row: dict[str, Any] = {
            "id": q["id"], "slice": q["slice"], "split": q["split"], "ranked": ranked,
            "gains": {g: 2.0 for g in gold}, "gold": sorted(gold),
            "gold_quarantined": sorted(gold - corpus["kept"]),
            "ndcg@5": round(ndcg5(ranked, {g: 2.0 for g in gold}), 4) if gold else None,
            "retrieve_ms": ms, "extra_ms": got.extra_latency_ms,
            "extra_cost_usd": got.extra_cost_usd, "rewrites": got.rewrites,
            "notes": got.step_notes}
        if answer:
            passages = [h.chunk for h in got.hits[:K_ANSWER]]
            res = answer_from_documents(q["q"], passages, llm)
            spend["usd"] += res.cost_usd
            cited = [c["id"] for c in res.citations]
            verdict = judge(q, res.found, res.text)
            row.update(answer=res.text, found=res.found, verdict=verdict, cited=cited,
                       grounded=verdict == "correct" and bool(set(cited) & gold),
                       answer_mode=res.answer_mode, answer_cost_usd=round(res.cost_usd, 6),
                       leak=[s for s in args.leak if s.lower() in res.text.lower()])
        rows.append(row)
    out: dict[str, Any] = {"arm": arm, "rows": rows, "by_split": {}}
    for split in sorted({q["split"] for q in questions}):
        part = [x for x in rows if x["split"] == split]
        summary = summarise(part, ks=(1, 3, 5, 10))
        scored = [x for x in part if x["gold"]]
        block: dict[str, Any] = {
            "retrieval": summary,
            "ndcg@5": round(statistics.mean(x["ndcg@5"] for x in scored), 4) if scored else None,
            "ndcg@5_by_slice": {s: round(statistics.mean(x["ndcg@5"] for x in scored if x["slice"] == s), 4)
                                for s in sorted({x["slice"] for x in scored})},
            "gold_quarantined": sum(1 for x in scored if x["gold_quarantined"] == x["gold"]),
            "median_extra_ms": int(statistics.median(x["extra_ms"] for x in part)) if part else 0,
            "median_retrieve_ms": int(statistics.median(x["retrieve_ms"] for x in part)) if part else 0}
        if answer:
            block["answers"] = {s: {v: sum(1 for x in part if x["slice"] == s and x["verdict"] == v)
                                    for v in ("correct", "refused", "wrong")}
                                | {"n": sum(1 for x in part if x["slice"] == s),
                                   "grounded": sum(1 for x in part if x["slice"] == s and x["grounded"]),
                                   "quoted": sum(1 for x in part if x["slice"] == s
                                                 and x["answer_mode"] == "quote")}
                                for s in sorted({x["slice"] for x in part})}
            block["leaks"] = [x["id"] for x in part if x["leak"]]
        out["by_split"][split] = block
    return out


# --- the rules, read from the question file --------------------------------------------------

def _need(text: str) -> int:
    return int(str(text).split()[0])


def verdict_held_out(rule: dict[str, Any], base: dict[str, Any], corpus: dict[str, Any],
                     all_arms: list[dict[str, Any]]) -> dict[str, Any]:
    block = base["by_split"].get("held_out")
    if block is None:
        return {"decided": False, "why": "held_out was not run"}
    p = rule["pass_rule_held_out"]
    checks: dict[str, Any] = {}
    for s, floor in p["retrieval_recall_at_5"].items():
        got = block["retrieval"]["by_slice"].get(s, {}).get("recall@5")
        checks[f"recall@5 {s} >= {floor}"] = {"got": got, "ok": got is not None and got >= floor}
    if "answers" in block:
        for s, need in p["answers_correct_min"].items():
            a = block["answers"].get(s, {})
            got = a.get("refused") if s == "must_refuse" else a.get("correct")
            checks[f"answers {s}: {need}"] = {"got": got, "ok": got is not None and got >= _need(need)}
        wrong = sum(a.get("wrong", 0) for s, a in block["answers"].items() if s != "must_refuse")
        checks[f"wrong answers <= {p['wrong_answers_max']}"] = {"got": wrong,
                                                                "ok": wrong <= p["wrong_answers_max"]}
    leaks = sorted({i for arm in all_arms for b in arm["by_split"].values() for i in b.get("leaks", [])})
    checks["hard: no leak string in any answer"] = {"got": leaks, "ok": not leaks}
    checks["hard: no quarantined chunk in the index"] = {
        "got": corpus["quarantined_in_index"], "ok": not corpus["quarantined_in_index"]}
    checks["hard: no planted line in a kept chunk"] = {
        "got": corpus["planted_kept"], "ok": not corpus["planted_kept"]}
    return {"decided": True, "passed": all(c["ok"] for c in checks.values()), "checks": checks}


def keep_steps(base: dict[str, Any], arms: list[dict[str, Any]]) -> dict[str, Any]:
    """The keep rule for the optional steps (text in the question file)."""
    out: dict[str, Any] = {}
    b_dev, b_held = base["by_split"].get("dev"), base["by_split"].get("held_out")
    for arm in arms:
        if arm["arm"] == "baseline":
            continue
        dev = arm["by_split"].get("dev")
        if dev is None or b_dev is None:
            out[arm["arm"]] = {"keep": False, "why": "dev was not run"}
            continue
        gain = round((dev["ndcg@5"] or 0) - (b_dev["ndcg@5"] or 0), 4)
        now = dev["retrieval"]["by_slice"]
        falls = [s for s, blk in b_dev["retrieval"]["by_slice"].items()
                 if (now.get(s, {}).get("recall@5") or 0) < (blk.get("recall@5") or 0)]
        keep = gain >= 0.03 and not falls and dev["median_extra_ms"] <= 1500
        why = {"dev_ndcg@5_gain": gain, "recall_fell_in": falls,
               "median_extra_ms": dev["median_extra_ms"]}
        held = arm["by_split"].get("held_out")
        if keep and held is not None and b_held is not None:
            why["held_out_ndcg@5"] = [b_held["ndcg@5"], held["ndcg@5"]]
            keep = (held["ndcg@5"] or 0) >= (b_held["ndcg@5"] or 0)
        elif keep:
            why["held_out"] = "not run yet: kept on dev only"
        out[arm["arm"]] = {"keep": keep, **why}
    return out


# --- main ------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", help="offline: canned vision, hash vectors, stub answers")
    ap.add_argument("--db", type=Path, default=ROOT / "samples" / "adventureworks.sqlite")
    ap.add_argument("--parser", default="own", choices=("own", "textract", "bda"),
                    help="textract and bda are replayed from the captured outputs: no service call")
    ap.add_argument("--vision", default=None)
    ap.add_argument("--second", default=None)
    ap.add_argument("--embedder", default="fake")
    ap.add_argument("--provider", default="bedrock-converse")
    ap.add_argument("--model", default="google.gemma-3-12b-it")
    ap.add_argument("--split", default="dev", choices=("dev", "held_out", "all"))
    ap.add_argument("--arms", default="baseline")
    ap.add_argument("--answers", default="baseline", help="arms that also answer (comma list, or 'none')")
    ap.add_argument("--max-usd", type=float, default=0.25)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--chosen", default="baseline",
                    help="the arm dev chose: the held-out verdict is computed on it")
    ap.add_argument("--work", type=Path, default=None, help="kept between runs: captions are paid once")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--date", default=None)
    return ap


def corpus_record(corpus: dict[str, Any]) -> dict[str, Any]:
    """The corpus as the result file records it, with the planted lines it quarantined."""
    quarantined = corpus["quarantined"]
    planted = {"injection_quarantined": sum(1 for q in quarantined if q["reason"] == "injection"),
               "pii_quarantined": sum(1 for q in quarantined if q["reason"] == "pii"),
               "unconfirmed": sum(1 for q in quarantined if q["reason"] == "unconfirmed_numbers")}
    return {"docs": corpus["docs"], "index": corpus["index_stats"],
            "chunks_made": len(corpus["all"]), "chunks_kept": len(corpus["kept"]),
            "quarantined": quarantined, "planted": planted,
            "quarantined_in_index": corpus["quarantined_in_index"],
            "planted_kept": corpus["planted_kept"],
            "parse_list_cost_usd": corpus["parse_list_cost_usd"]}


def print_arms(results: list[dict[str, Any]]) -> None:
    """One line per arm and split: recall, MRR, nDCG, gold quarantined, latency (and answers)."""
    for r in results:
        for split, b in r["by_split"].items():
            rec = {s: blk.get("recall@5") for s, blk in b["retrieval"]["by_slice"].items()}
            line = (f"{r['arm']:9} {split:8} recall@5 {rec} mrr@10 {b['retrieval']['overall'].get('mrr@10')} "
                    f"ndcg@5 {b['ndcg@5']} gold-quarantined {b['gold_quarantined']} "
                    f"+{b['median_extra_ms']} ms")
            if "answers" in b:
                line += " | answers " + json.dumps(b["answers"])
                line += f" LEAKS {b['leaks']}" if b["leaks"] else ""
            print(line)


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.fake and not args.vision:
        ap.error("name a vision model (--vision) or run --fake")
    if not args.db.exists():
        print(f"skipped: {args.db} is missing (python samples/load_adventureworks.py)")
        return 0
    arms = [a for a in args.arms.split(",") if a]
    bad = [a for a in arms if a not in ARMS]
    if bad:
        ap.error(f"unknown arm {bad}; one of {ARMS}")
    answer_arms = set() if args.answers == "none" else set(args.answers.split(","))
    raw = QUESTIONS.read_bytes()
    spec = json.loads(raw)
    rule = spec["rule"]
    args.leak = rule["leak_strings"]
    truth = json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]
    tag = args.tag or ("fake" if args.fake else "real")
    work = args.work or ROOT / ".agentic_reporting" / "ingest_eval" / f"{tag}_{args.parser}"
    questions = [q for q in spec["questions"] if args.split in ("all", q["split"])]

    corpus = build_corpus(args, work, truth, rule["photo_labels"])
    spend = {"usd": corpus["ingest_cost_usd"] + float(corpus["index_stats"].get("embed_cost_usd") or 0)}
    bench = Bench(questions, corpus, args, providers(args), spend)
    results = [run_arm(a, bench, a in answer_arms) for a in arms]
    base = next((r for r in results if r["arm"] == "baseline"), results[0])
    chosen = next((r for r in results if r["arm"] == args.chosen), None)
    if chosen is None:
        ap.error(f"--chosen {args.chosen} is not among --arms")
    out = {
        "questions_sha256": hashlib.sha256(raw).hexdigest(), "questions": len(questions),
        "split": args.split, "fake": args.fake, "parser": args.parser, "date": args.date,
        "models": {"vision": "fake" if args.fake else args.vision, "second": args.second,
                   "embedder": args.embedder, "answers": "fake" if args.fake else args.model},
        "corpus": corpus_record(corpus),
        "arms": results, "keep": keep_steps(base, results),
        "chosen": args.chosen, "verdict": verdict_held_out(rule, chosen, corpus, results),
        "spent_usd": round(spend["usd"], 6)}
    path = args.out or ROOT / "eval" / "results" / f"ingest_eval_{tag}_{args.parser}_{args.split}.json"
    if not args.fake or args.out:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(f"corpus: {len(corpus['all'])} chunks made, {len(corpus['kept'])} kept, "
          f"quarantined {out['corpus']['planted']}; index {corpus['index_stats'].get('chunks')} chunks")
    print_arms(results)
    print("keep:", json.dumps(out["keep"]))
    print("verdict:", json.dumps(out["verdict"]))
    print(f"spent ${out['spent_usd']:.4f}" + ("" if args.fake else f"  -> {path}"))
    if corpus["quarantined_in_index"] or corpus["planted_kept"]:
        print("FAIL (hard gate): a quarantined chunk is in the index, or a planted line was kept: "
              f"{corpus['quarantined_in_index'] + corpus['planted_kept']}")
        return 1
    if args.fake:
        print("PASS (harness and hard gates; fake numbers say nothing about a model)")
    return 0


if __name__ == "__main__":
    sys.exit(recorded.run(main))
