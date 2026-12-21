"""Reviewed sections in, a checked and time-split training set out (ADR-0027).

    rows (gate_review export, bronze.jsonl)
      -> grade each: gold (a person edited it) / silver (approved unchanged) / bronze (no person)
      -> re-run the number checker and the skill rules on every TARGET; a failure is dropped
      -> split BY TIME: report month <= 2013-03 is train, 2013-04 .. 2013-11 is test
      -> train.jsonl, test.jsonl (Nova chat format), examples.jsonl, manifest.json

The target is what the model should have written: the published text for gold and silver,
the model's own draft for bronze (it passed every check, but no person read it). Every
target is code-verified as well as approved: the checker runs again here, so a target with a
number that is not in its facts can never teach the model to write one.

The model must keep the product's contract, so the target is the JSON the drafting step
expects, ``{"text", "numbers_used"}``. The citations are not typed by anyone: the checker
works them out from the facts (``cite``), then checks them like a model's.

Never a random split: a report month in training leaks its neighbours (the trend section
of May shows April). A month after ``TRAIN_LAST`` can never reach train.jsonl.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agentic_reporting.check import ROW_COUNT, RowText, check_section, row_labels
from agentic_reporting.draft import SYSTEM_PROMPT, user_message
from agentic_reporting.skill_checks import SkillChecks, skill_problems
from finetuning.section_writer import config

# The record shape Amazon Nova fine-tuning on Bedrock reads: one JSON object per line, with
# "schemaVersion", an optional "system" list, and "messages" that start with the user and end
# with the assistant. Text only. Source (read 2026-12-05):
#   https://docs.aws.amazon.com/nova/latest/userguide/fine-tune-prepare-data-understanding.html
NOVA_SCHEMA_VERSION = "bedrock-conversation-2024"
# The same page: a prompt that contains one of these words fails the training job.
NOVA_RESERVED = ("User:", "Bot:", "Assistant:", "System:", "<image>", "<video>", "[EOS]")
UNVERIFIED = "[unverified]"
GRADE_RANK = {config.GOLD: 0, config.SILVER: 1, config.BRONZE: 2}
BRONZE_MODES = ("off", "train", "all")


# ------------------------------------------------------------------ one row
def grade_of(row: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """``(grade, target text, drop reason)``. Exactly one of grade and reason is None."""
    if row.get("source") == "bronze":
        if row.get("draft_text") and row.get("draft_ok"):
            return config.BRONZE, row["draft_text"], None
        return None, None, "bronze draft did not pass every check"
    if row.get("decision") != "approved":
        return None, None, "report rejected"
    if not row.get("published_text"):
        return None, None, "section not drafted"
    return (config.GOLD if row.get("edited") else config.SILVER), row["published_text"], None


def cite(text: str, query: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """``(numbers_used, unsupported)`` for a text: each number matched to its fact by the
    checker. ``unsupported`` lists the numbers no fact matches."""
    labels = row_labels(query.get("columns") or [], query.get("rows") or [])
    c = check_section(text, query.get("facts") or {}, query.get("dates_ok") or [], None,
                      RowText(labels))
    used, seen = [], set()
    for key in c.matched.values():
        if key == ROW_COUNT or key in seen or key not in (query.get("facts") or {}):
            continue
        seen.add(key)
        used.append({"value": float(query["facts"][key]), "fact_key": key})
    return used, c.unsupported


def check_target(row: dict[str, Any], text: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Re-run the checks on a target. ``(numbers_used, None)`` or ``(None, why it fails)``."""
    if UNVERIFIED in text:
        return None, "published with [unverified]"
    q = row.get("query") or {}
    used, unsupported = cite(text, q)
    if unsupported:
        return None, f"fails the number checker: {', '.join(unsupported)}"
    labels = row_labels(q.get("columns") or [], q.get("rows") or [])
    c = check_section(text, q.get("facts") or {}, q.get("dates_ok") or [], used, RowText(labels))
    if not c.ok:
        return None, f"fails the number checker: {', '.join(c.problems())}"
    if row.get("skill_checks"):
        rules = SkillChecks.model_validate(row["skill_checks"])
        problems = skill_problems(rules, row["section_id"], text, c.matched)
        if problems:
            return None, f"breaks a skill rule: {problems[0]}"
    return used, None


def split_of(month: str | None) -> str | None:
    """``train``, ``test``, or None (outside the replay window). By report month only."""
    if not month:
        return None
    if config.REPLAY_FIRST <= month <= config.TRAIN_LAST:
        return "train"
    if config.TEST_FIRST <= month <= config.TEST_LAST:
        return "test"
    return None


def section_of(row: dict[str, Any]) -> dict[str, Any]:
    """The four section fields the drafting prompt reads."""
    return {"id": row["section_id"], "heading": row["heading"], "prompt": row["instruction"],
            "max_words": row["max_words"]}


def example_of(row: dict[str, Any], bronze: str = "off") -> tuple[dict[str, Any] | None, str | None]:
    """One example, or ``(None, drop reason)``. Every reason is a short plain sentence."""
    grade, target, why = grade_of(row)
    if why:
        return None, why
    split = split_of(row.get("report_month"))
    if split is None:
        return None, f"report month {row.get('report_month')} is outside the time window"
    if grade == config.BRONZE and (bronze == "off" or (bronze == "train" and split == "test")):
        return None, f"bronze not used here (--bronze {bronze})"
    trained = (row.get("forecast_meta") or {}).get("trained_through")
    if trained and trained > row["report_month"]:
        return None, (f"forecast trained through {trained}, after the report month "
                      f"{row['report_month']} (it would leak the future)")
    used, why = check_target(row, target)
    if why:
        return None, why
    ex = {
        "id": f"{row['thread']}:{row['section_id']}", "grade": grade, "split": split,
        "report_month": row["report_month"], "skill": row["skill"],
        "skill_version": row.get("skill_version"), "skill_checks": row.get("skill_checks"),
        "section_id": row["section_id"], "section": section_of(row),
        "query": {k: (row.get("query") or {}).get(k) for k in ("columns", "rows", "facts",
                                                                 "dates_ok", "truncated")},
        "target_text": target, "target_numbers": used, "draft_text": row.get("draft_text"),
        "edited": bool(row.get("edited")), "reason": row.get("reason"),
        "model": row.get("model"), "reviewer": row.get("reviewer"), "thread": row["thread"],
    }
    record = nova_record(ex)
    blob = json.dumps(record)
    if any(word in blob for word in NOVA_RESERVED):
        return None, "contains a word Nova reserves (User:, Assistant:, ...)"
    if len(blob) / config.CHARS_PER_TOKEN > config.NOVA_MAX_TOKENS:
        return None, f"longer than Nova's {config.NOVA_MAX_TOKENS} token limit (estimate)"
    return ex, None


# ------------------------------------------------------------------ the Nova record
def target_json(ex: dict[str, Any]) -> str:
    """What the assistant says: the drafting step's JSON, so the tuned model keeps the contract."""
    return json.dumps({"text": ex["target_text"], "numbers_used": ex["target_numbers"]},
                      ensure_ascii=False)


def nova_record(ex: dict[str, Any]) -> dict[str, Any]:
    """One training line. The prompt is the B0 prompt, exactly as the product sends it."""
    return {
        "schemaVersion": NOVA_SCHEMA_VERSION,
        "system": [{"text": SYSTEM_PROMPT}],
        "messages": [
            {"role": "user", "content": [{"text": user_message(ex["section"], ex["query"])}]},
            {"role": "assistant", "content": [{"text": target_json(ex)}]},
        ],
    }


# ------------------------------------------------------------------ the whole set
def build(rows: list[dict[str, Any]], bronze: str = "off"
          ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """``(examples, dropped)``. One example per (skill, section, report month): the best grade
    wins (gold, then silver, then bronze), then the latest decision."""
    if bronze not in BRONZE_MODES:
        raise ValueError(f"bronze must be one of {BRONZE_MODES}")
    groups: dict[tuple[str, str, str], list[tuple[dict[str, Any], str]]] = {}
    dropped: list[dict[str, str]] = []
    for row in rows:
        ex, why = example_of(row, bronze)
        if ex is None:
            dropped.append({"id": f"{row.get('thread', '?')}:{row.get('section_id', '?')}",
                            "reason": why or "?"})
            continue
        key = (ex["skill"], ex["section_id"], ex["report_month"])
        groups.setdefault(key, []).append((ex, row.get("decided_at") or ""))
    examples = []
    for group in groups.values():
        group.sort(key=lambda p: (p[1], p[0]["id"]), reverse=True)     # latest first
        group.sort(key=lambda p: GRADE_RANK[p[0]["grade"]])            # then best grade first
        examples.append(group[0][0])
        dropped += [{"id": ex["id"], "reason": "duplicate of a better example "
                                               "(same report month and section)"}
                    for ex, _ in group[1:]]
    examples.sort(key=lambda e: (e["report_month"], e["skill"], e["section_id"]))
    return examples, dropped


def counts(examples: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    out = {s: {g: 0 for g in config.GRADES} | {"total": 0} for s in ("train", "test")}
    for e in examples:
        out[e["split"]][e["grade"]] += 1
        out[e["split"]]["total"] += 1
    return out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path: Path, lines: list[dict[str, Any]], sort_keys: bool = True) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for line in lines:
            f.write(json.dumps(line, ensure_ascii=False, sort_keys=sort_keys) + "\n")


def write(out: str | Path, examples: list[dict[str, Any]], dropped: list[dict[str, str]],
          inputs: list[dict[str, Any]] | None = None, bronze: str = "off") -> dict[str, Any]:
    """Write train.jsonl, test.jsonl, examples.jsonl and manifest.json; return the manifest."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for split in ("train", "test"):
        _write(out / f"{split}.jsonl", [nova_record(e) for e in examples if e["split"] == split],
               sort_keys=False)       # keep the order of the AWS example: schemaVersion first
    _write(out / "examples.jsonl", examples)
    by_reason: dict[str, int] = {}
    for d in dropped:
        head = d["reason"].split(":")[0]
        by_reason[head] = by_reason.get(head, 0) + 1
    files = {name: _sha(out / name) for name in ("train.jsonl", "test.jsonl", "examples.jsonl")}
    months = {s: sorted({e["report_month"] for e in examples if e["split"] == s})
              for s in ("train", "test")}
    reviewed = [e for e in examples if e["grade"] in config.REVIEWED]
    manifest = {
        "schema": 1, "config": config.as_dict(), "bronze": bronze, "inputs": inputs or [],
        "counts": counts(examples),
        "reviewed": len(reviewed), "edited": sum(1 for e in reviewed if e["grade"] == config.GOLD),
        "bronze_examples": sum(1 for e in examples if e["grade"] == config.BRONZE),
        "split": {"rule": "time", "train_last": config.TRAIN_LAST,
                  "test_first": config.TEST_FIRST, "test_last": config.TEST_LAST,
                  "train_months": months["train"], "test_months": months["test"],
                  "threads_in_both": sorted({e["thread"] for e in examples if e["split"] == "train"}
                                            & {e["thread"] for e in examples
                                               if e["split"] == "test"})},
        "dropped": {"count": len(dropped), "by_reason": dict(sorted(by_reason.items())),
                    "rows": dropped},
        "files": files,
        "content_sha256": hashlib.sha256("".join(files[k] for k in sorted(files)).encode()).hexdigest(),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    return manifest


def read_examples(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
