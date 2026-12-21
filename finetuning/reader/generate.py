"""Build the question-reader data set: generate, verify by code, split, write. $0, no model.

    python -m finetuning.reader.generate                    # -> finetuning/data/reader/
    python -m finetuning.reader.generate --out DIR --scale 0.1   # a small copy for tests

Steps:
1. For every governed metric x answer kind (total, filter, group, rank, trend, compare,
   combo), fill templates from ``families.py`` with words and values from ``vocab.py``.
   Plus ask-back (no metric, ambiguous metric) and refusals (out of scope, unknown metric,
   personal data, write requests).
2. ``verify.check`` every example against the product's own parsers; a failure is dropped
   and counted in the manifest with its reason.
3. A question appears once across all splits; the same question with two labels is dropped.
   No question may match an evaluation set (golden chat questions, the plain-words dev and
   sealed sets once written).
4. Splits: ``train`` and ``val`` share families; ``val_heldout`` uses only held-out
   templates, words and values, never seen in train.
5. Writes ``examples.jsonl`` (the canonical rows), ``hf/<split>.jsonl`` (chat messages, for
   QLoRA), ``nova/<split>.jsonl`` (Bedrock conversation format), ``schema.json``,
   ``sample.jsonl`` and ``manifest.json`` (counts, coverage, drops, the G1 gate, hashes).

The rewording pass with a large model (plan phase 5) is a separate, paid step that reads
``examples.jsonl``; this file is the $0 base it starts from.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from finetuning.reader import config, families, verify
from finetuning.reader.schema import JSON_SCHEMA, SYSTEM_PROMPT, Filter, Rank, ReadRequest
from finetuning.reader.vocab import Vocab, load

ANSWER_KINDS = list(families.ANSWER)
SPLITS = ("train", "val", "val_heldout")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
SLOT_RE = re.compile(r"\{(\w+)\}")
PREP_RE = re.compile(r"^(?:in the|over the|for the|in|for|over|during|across)\s+")


def intended(surface: str) -> str:
    """The time words the template meant, without the preposition.

    "over the last 3 months" -> "last 3 months"
    """
    return PREP_RE.sub("", surface.lower())


def norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9%]+", text.lower()))


def _pick(rng: random.Random, pair: tuple[list[Any], list[Any]], held: bool, p_held: float = 0.5) -> Any:
    """From (train, held-out) lists. Train never sees held-out; held-out mixes both."""
    train, heldout = pair
    if held and heldout and rng.random() < p_held:
        return rng.choice(heldout)
    return rng.choice(train)


def _templates(lst: list[str], held: bool) -> list[str]:
    return lst[-families.HELDOUT_TEMPLATES:] if held else lst[:-families.HELDOUT_TEMPLATES]


def _time(rng: random.Random, surface: str) -> str:
    y = rng.choice(families.YEARS)
    m = rng.randrange(12)
    return surface.format(y=min(y, 2012) if "{y1}" in surface else y,
                          y1=min(y, 2012) + 1, k=rng.choice([2, 3, 4, 6, 9, 12]) if "days" not in surface
                          else rng.choice([7, 14, 30, 60, 90]), q=rng.randint(1, 4),
                          M=MONTHS[m], Mon=MONTHS[m][:3])


@dataclass
class Draft:
    """One template being filled: its slots, the words chosen so far and the label they make."""

    tpl: str
    slots: set[str]
    held: bool
    columns: list[Any]
    sub: dict[str, str] = field(default_factory=dict)
    label: dict[str, Any] = field(default_factory=lambda: {
        "group_by": [], "filters": [], "time": None, "grain": None, "compare": None, "rank": None})
    used: set[str] = field(default_factory=set)


class Builder:
    def __init__(self, vocab: Vocab, rng: random.Random):
        self.v, self.rng = vocab, rng

    def _value(self, col: Any, held: bool) -> str:
        if held and col.heldout_values and self.rng.random() < 0.5:
            return self.rng.choice(col.heldout_values)
        return self.rng.choice(col.values)

    def fill(self, tpl: str, metric: str | None, held: bool,
             status: str = "answer") -> tuple[str, dict[str, Any]] | None:
        slots = set(SLOT_RE.findall(tpl))
        cols = self.v.columns_for(metric) if metric else list(self.v.columns.values())
        draft = Draft(tpl=tpl, slots=slots, held=held, columns=cols)
        self._fill_metric(draft, metric)
        if not self._fill_columns(draft) or not self._fill_value(draft):
            return None
        self._fill_time(draft)
        self._fill_rank(draft)
        self._fill_words(draft)
        text = tpl.format(**{k: draft.sub.get(k, "") for k in slots})
        return self._finish(text), draft.label

    def _fill_metric(self, draft: Draft, metric: str | None) -> None:
        """The metric's word: the asked metric's own words, or any metric's for an ``{m}`` slot."""
        rng, v = self.rng, self.v
        if metric:
            draft.sub["m"] = _pick(rng, (v.metrics[metric].words, v.metrics[metric].heldout_words),
                                   draft.held)
        elif "m" in draft.slots:
            draft.sub["m"] = rng.choice(rng.choice(list(v.metrics.values())).words)

    def _fill_columns(self, draft: Draft) -> bool:
        """The ``{d}`` and ``{d2}`` grouping columns; False if no column is left to use."""
        rng = self.rng
        for key in ("d", "d2"):
            if key in draft.slots or key + "s" in draft.slots:
                options = [c for c in draft.columns if c.name not in draft.used]
                if "where the {d} is {v}" in draft.tpl:   # the column word names the filter, not a grouping
                    options = [c for c in options if c.values]
                if not options:
                    return False
                c = rng.choice(options)
                draft.used.add(c.name)
                sing, plur = _pick(rng, (c.words, c.heldout_words), draft.held)
                draft.sub[key], draft.sub[key + "s"] = sing, plur
                draft.label["group_by"].append(c.name)
        return True

    def _fill_value(self, draft: Draft) -> bool:
        """The ``{v}`` filter value and its filter; False if no column has values to use."""
        if "v" not in draft.slots:
            return True
        rng = self.rng
        options = [c for c in draft.columns if c.name not in draft.used and c.values]
        if "where the {d} is {v}" in draft.tpl:
            options = [self.v.columns[draft.label["group_by"].pop()]]
        if not options:
            return False
        c = rng.choice(options)
        val = self._value(c, draft.held)
        draft.sub["v"] = val if rng.random() < 0.6 else val.lower()
        draft.label["filters"].append({"column": c.name, "phrase": val.lower()})
        return True

    def _fill_time(self, draft: Draft) -> None:
        """The ``{T}`` (optional), ``{t}`` and ``{cmp}`` time words and the label's time."""
        rng, slots, held, sub, label = self.rng, draft.slots, draft.held, draft.sub, draft.label
        if "T" in slots and rng.random() < 0.7:
            t = _time(rng, _pick(rng, families.TIME, held))
            sub["T"], label["time"] = " " + t, intended(t)
        if "cmp" in slots:
            rel, prim, cmps = rng.choice(families.COMPARE)
            sub["t"] = _time(rng, _pick(rng, prim, held))
            sub["cmp"] = _pick(rng, cmps, held)
            label["compare"], label["time"] = rel, intended(sub["t"])
        elif "t" in slots:
            sub["t"] = _time(rng, _pick(rng, families.TIME, held))
            label["time"] = intended(sub["t"])

    def _fill_rank(self, draft: Draft) -> None:
        """The ``{ntop}`` / ``{nbot}`` count and the label's rank."""
        rng, label = self.rng, draft.label
        for key, order in (("ntop", "top"), ("nbot", "bottom")):
            if key in draft.slots:
                size = len(self.v.all_values[label["group_by"][0]]) if label["group_by"] else 100
                n = rng.choice([k for k in families.RANK_N if k < size] or [2])
                draft.sub[key] = families.RANK_WORDS[n] if rng.random() < 0.25 else str(n)
                label["rank"] = {"order": order, "n": n}

    def _fill_words(self, draft: Draft) -> None:
        """The grain words and the ask-back and refusal words: ambiguous, unknown, country, year."""
        rng, slots, held, sub = self.rng, draft.slots, draft.held, draft.sub
        if "gby" in slots or "gadj" in slots:
            unit = rng.choice(list(families.GRAINS))
            by_words, adjectives = families.GRAINS[unit]
            sub["gby"], sub["gadj"] = rng.choice(by_words), rng.choice(adjectives)
            draft.label["grain"] = unit
        if "am" in slots:
            sub["am"] = _pick(rng, families.AMBIGUOUS_WORDS, held)
        if "um" in slots:
            sub["um"] = _pick(rng, families.UNKNOWN_METRIC_WORDS, held)
        if "country" in slots:
            sub["country"] = rng.choice(families.COUNTRIES)
        if "y" in slots:
            sub["y"] = str(rng.choice(families.YEARS))

    def _finish(self, text: str) -> str:
        """One space between words, a random capital or lower case, and sometimes a question mark."""
        rng = self.rng
        text = " ".join(text.split())
        text = text[0].upper() + text[1:] if rng.random() < 0.65 else text.lower()
        if re.match(r"(?i)(what|which|how|can|was|where|who)\b", text) and rng.random() < 0.7:
            text += "?"
        return text

    def answer(self, kind: str, metric: str, held: bool) -> tuple[str, ReadRequest, str] | None:
        tpls = _templates(families.ANSWER[kind], held)
        i = self.rng.randrange(len(tpls))
        got = self.fill(tpls[i], metric, held)
        if not got:
            return None
        text, lab = got
        number = i + (len(families.ANSWER[kind]) - families.HELDOUT_TEMPLATES if held else 0)
        return text, _request("answer", None, metric, lab), f"{kind}:{number}"

    def other(self, status: str, held: bool) -> tuple[str, ReadRequest, str] | None:
        table = families.ASK_BACK if status == "ask_back" else families.REFUSE
        reason = self.rng.choice(list(table))
        tpls = _templates(table[reason], held)
        i = self.rng.randrange(len(tpls))
        got = self.fill(tpls[i], None, held, status)
        if not got:
            return None
        text, lab = got
        if status == "refuse":
            lab = {}
        return text, _request(status, reason, None, lab), f"{reason}:{i}"


def _request(status: str, reason: str | None, metric: str | None, lab: dict[str, Any]) -> ReadRequest:
    return ReadRequest(status=status, reason=reason, metric=metric, group_by=lab.get("group_by", []),
                       filters=[Filter(**f) for f in lab.get("filters", [])], time=lab.get("time"),
                       grain=lab.get("grain"), compare=lab.get("compare"),
                       rank=Rank(**lab["rank"]) if lab.get("rank") else None)


def eval_questions() -> set[str]:
    out: set[str] = set()
    for p in config.EVAL_SETS:
        if not p.exists():
            continue
        doc = json.loads(p.read_text(encoding="utf-8"))
        rows = doc["questions"] if isinstance(doc, dict) else doc
        out |= {norm(r["question"] if isinstance(r, dict) else r) for r in rows}
    return out


Built = tuple[list[dict[str, Any]], Counter, dict[str, list[str]], int]


class Collector:
    """Keeps a generated example only if it passes ``verify.check``, matches no evaluation
    question and is new; counts every drop with its reason."""

    def __init__(self, vocab: Vocab, evals: set[str]) -> None:
        self.vocab, self.evals = vocab, evals
        self.seen: dict[str, tuple[str, str]] = {}          # norm question -> (label json, split)
        self.rows: list[dict[str, Any]] = []
        self.dropped: Counter = Counter()
        self.drop_examples: dict[str, list[str]] = defaultdict(list)
        self.conflicts: set[str] = set()

    def take(self, split: str, made: tuple[str, ReadRequest, str] | None, kind: str) -> bool:
        """Keep the example (True) or count why it was dropped (False)."""
        if made is None:
            self.dropped["template could not be filled"] += 1
            return False
        text, req, family = made
        why = self._drop_reason(text, req)
        if why:
            self.dropped[why] += 1
            if len(self.drop_examples[why]) < 3:
                self.drop_examples[why].append(text)
            return False
        self.seen[norm(text)] = (req.to_json(), split)
        self.rows.append({"split": split, "kind": kind, "family": family, "metric": req.metric,
                          "status": req.status, "question": text,
                          "request": json.loads(req.to_json())})
        return True

    def _drop_reason(self, text: str, req: ReadRequest) -> str | None:
        """Why the example may not be kept, or None."""
        why = verify.check(text, req, self.vocab)
        key = norm(text)
        if why is None and key in self.evals:
            why = "matches an evaluation question"
        if why is None and key in self.seen:
            if self.seen[key][0] != req.to_json():
                self.conflicts.add(key)
                why = "same question, different label"
            else:
                why = "duplicate"
        return why


PER_CELL = {"train": config.TRAIN_PER_CELL, "val": config.VAL_PER_CELL,
            "val_heldout": config.HELDOUT_PER_CELL}


def _collect_answers(builder: Builder, collector: Collector, split: str, scale: float) -> None:
    """Answer examples for every metric x kind cell of one split, up to the cell's target."""
    held = split == "val_heldout"
    target = max(1, round(PER_CELL[split] * scale))
    for metric in builder.v.metrics:
        for kind in ANSWER_KINDS:
            got = tries = 0
            while got < target and tries < target * 20:
                tries += 1
                got += collector.take(split, builder.answer(kind, metric, held), kind)


def _collect_others(builder: Builder, collector: Collector, split: str, scale: float) -> None:
    """Ask-back and refusal examples for one split, up to each one's target."""
    held = split == "val_heldout"
    for status, sizes in (("ask_back", config.ASK_BACK), ("refuse", config.REFUSE)):
        target = max(1, round(sizes[split] * scale))
        got = tries = 0
        while got < target and tries < target * 30:
            tries += 1
            got += collector.take(split, builder.other(status, held), status)


def build(scale: float = 1.0, seed: int = config.SEED) -> Built:
    vocab = load()
    rng = random.Random(seed)
    b = Builder(vocab, rng)
    evals = eval_questions()
    collector = Collector(vocab, evals)
    for split in SPLITS:
        _collect_answers(b, collector, split, scale)
        _collect_others(b, collector, split, scale)

    # a question seen with two labels anywhere is ambiguous: remove every copy of it
    dropped = collector.dropped
    before = len(collector.rows)
    rows = [r for r in collector.rows if norm(r["question"]) not in collector.conflicts]
    if before - len(rows):
        dropped["same question, different label (earlier copy)"] += before - len(rows)
    order = {s: i for i, s in enumerate(SPLITS)}
    rng2 = random.Random(seed + 1)
    rng2.shuffle(rows)
    rows.sort(key=lambda r: order[r["split"]])
    for r in rows:
        r["id"] = hashlib.sha256(r["question"].encode("utf-8")).hexdigest()[:12]
    return rows, dropped, dict(collector.drop_examples), len(evals)


# --------------------------------------------------------------------------- writing
def hf_record(r: dict[str, Any]) -> dict[str, Any]:
    return {"messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": r["question"]},
                         {"role": "assistant", "content": _target(r)}]}


def nova_record(r: dict[str, Any]) -> dict[str, Any]:
    return {"schemaVersion": "bedrock-conversation-2024", "system": [{"text": SYSTEM_PROMPT}],
            "messages": [{"role": "user", "content": [{"text": r["question"]}]},
                         {"role": "assistant", "content": [{"text": _target(r)}]}]}


def _target(r: dict[str, Any]) -> str:
    return json.dumps(r["request"], ensure_ascii=False, separators=(",", ":"))


def _write(path: Path, lines: list[dict[str, Any]]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines)
    path.write_text(text, encoding="utf-8", newline="\n")
    return {"rows": len(lines), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "est_tokens": len(text) // config.CHARS_PER_TOKEN}


def _code_hash() -> str:
    h = hashlib.sha256()
    for p in sorted((config.ROOT / "finetuning" / "reader").glob("*.py")) + \
            [config.ROOT / "specs" / "metrics.yaml", config.ROOT / "specs" / "entities.yaml"]:
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def write(out: Path, built: Built, scale: float) -> dict[str, Any]:
    rows, dropped, drop_examples, n_eval = built
    files: dict[str, Any] = {"examples.jsonl": _write(out / "examples.jsonl", rows)}
    for split in SPLITS:
        part = [r for r in rows if r["split"] == split]
        files[f"hf/{split}.jsonl"] = _write(out / "hf" / f"{split}.jsonl", [hf_record(r) for r in part])
        files[f"nova/{split}.jsonl"] = _write(out / "nova" / f"{split}.jsonl", [nova_record(r) for r in part])
    sample: list[dict[str, Any]] = []
    for kind in ANSWER_KINDS + ["ask_back", "refuse"]:
        sample += [r for r in rows if r["split"] == "train" and r["kind"] == kind][:6]
    files["sample.jsonl"] = _write(out / "sample.jsonl", sample)
    (out / "schema.json").write_text(json.dumps(JSON_SCHEMA, indent=1) + "\n", encoding="utf-8", newline="\n")

    by = lambda key: {s: dict(Counter(r[key] for r in rows if r["split"] == s)) for s in SPLITS}  # noqa: E731
    grid: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        if r["split"] == "train" and r["status"] == "answer":
            grid[r["metric"]][r["kind"]] += 1
    cells = [grid[m][k] for m in grid for k in ANSWER_KINDS]
    verified = sum(1 for r in rows if r["split"] == "train" and r["status"] == "answer")
    full = scale >= 1.0
    g1 = [
        {"rule": f"at least {config.G1_MIN_VERIFIED} verified answer examples in train", "value": verified,
         "pass": verified >= config.G1_MIN_VERIFIED},
        {"rule": f"every metric x kind cell in train has at least {config.G1_MIN_CELL}", "value": min(cells),
         "pass": min(cells) >= config.G1_MIN_CELL},
        {"rule": "zero overlap with the evaluation sets (exact, after normalising)", "value": 0, "pass": True,
         "eval_questions_checked": n_eval},
    ]
    manifest = {
        "version": config.VERSION, "seed": config.SEED, "scale": scale, "anchor": config.ANCHOR.isoformat(),
        "source": ("AdventureWorks DW (Microsoft sample, MIT) via samples/load_adventureworks.py; "
                   "no customer data"),
        "code_sha256": _code_hash(),
        "system_prompt_est_tokens": len(SYSTEM_PROMPT) // config.CHARS_PER_TOKEN,
        "rows_per_split": {s: sum(1 for r in rows if r["split"] == s) for s in SPLITS},
        "status_per_split": by("status"), "kind_per_split": by("kind"),
        "train_metric_by_kind": {m: dict(v) for m, v in grid.items()},
        "dropped": dict(dropped.most_common()), "dropped_examples": drop_examples,
        "g1_data_gate": {"pass": full and all(x["pass"] for x in g1), "rules": g1,
                         "note": "" if full else "scaled-down copy: never train on it"},
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(config.DATA_DIR))
    ap.add_argument("--scale", type=float, default=1.0, help="fraction of the full size (tests use 0.05)")
    a = ap.parse_args(argv)
    m = write(Path(a.out), build(a.scale), a.scale)
    print(json.dumps({"rows": m["rows_per_split"], "dropped": m["dropped"],
                      "g1": m["g1_data_gate"]["pass"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
