"""The findings the dependency scan accepts (``.github/workflows/scan.yml``), and why they cannot reach us.

The scan accepts a finding only when two things hold: no fixed release exists, and this product never
reaches the flawed function. The scan checks the first on every run. These tests check the second for
Pillow and LightGBM, and ``orjson_guard.py`` checks it for orjson. The reasons, one finding at a time,
are in the observability runbook, section 9. Change that page with the list in ``scan.yml``.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCAN = ROOT / ".github" / "workflows" / "scan.yml"
# Every folder whose Python is ours and can reach an image. Tests are left out: they name the functions.
OURS = ("agentic_reporting", "demand_agent", "forecasting", "sales_pipeline", "infra", "eval", "samples",
        "skills", "finetuning")
FINDING = re.compile(r"(?:PYSEC-\d{4}-\d+|CVE-\d{4}-\d+|GHSA(?:-[0-9a-z]{4}){3})")

# Pillow, CVE-2026-137940: only ``ImageMath`` divides and takes remainders of whole pictures.
IMAGE_MATH = re.compile(r"\bImageMath\b")
# LightGBM, CVE-2026-92786: a model read from text, then asked for each feature's contribution.
MODEL_FROM_TEXT = re.compile(
    r"\b(?:pred_contrib|Booster|model_file|model_str|model_from_string|init_model)\b")


def _accepted() -> dict[str, set[str]]:
    """``{pinned list: accepted finding ids}``, as the scan's job reads them."""
    job = yaml.safe_load(SCAN.read_text(encoding="utf-8"))["jobs"]["python"]
    return {row["requirements"]: set(row["accepted"].split()) for row in job["strategy"]["matrix"]["include"]}


def _ours_matching(pattern: re.Pattern[str]) -> list[str]:
    return [str(path.relative_to(ROOT)) for folder in OURS for path in (ROOT / folder).rglob("*.py")
            if "build" not in path.relative_to(ROOT).parts
            and pattern.search(path.read_text(encoding="utf-8", errors="ignore"))]


def test_the_scan_reads_the_two_lists_the_images_install():
    accepted = _accepted()
    assert sorted(accepted) == ["forecasting/requirements-lambda.txt", "infra/service/requirements.txt"]
    assert all((ROOT / pinned_list).is_file() for pinned_list in accepted)


def test_every_accepted_entry_is_one_finding_id():
    """A typing slip in the list would switch a finding off without anyone having decided it."""
    entries = set().union(*_accepted().values())
    assert entries and all(FINDING.fullmatch(entry) for entry in entries)


def test_an_accepted_finding_has_a_review_date():
    job = yaml.safe_load(SCAN.read_text(encoding="utf-8"))["jobs"]["python"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", job["env"]["REVIEW_BY"])


def test_our_code_never_uses_pillows_image_arithmetic():
    assert _ours_matching(IMAGE_MATH) == []


def test_our_code_never_reads_a_lightgbm_model_from_text_or_asks_for_contributions():
    assert _ours_matching(MODEL_FROM_TEXT) == []
