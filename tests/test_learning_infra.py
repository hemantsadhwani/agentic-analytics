"""The learning job's image has its test questions, and its switch is off (ADR-0046)."""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))

import package_pipeline_source  # noqa: E402  infra/ is not a package

from agentic_reporting.learning.library import YESES  # noqa: E402  infra/ is not a package
from agentic_reporting.learning.regression import QUESTION_FILES, open_questions  # noqa: E402


def test_the_image_holds_every_question_file_and_no_held_out_one(tmp_path):
    package_pipeline_source.build(tmp_path / "s.zip", "abc1234")
    with zipfile.ZipFile(tmp_path / "s.zip") as packed:
        names = {Path(name).name for name in packed.namelist() if name.startswith("eval/")}
        packed.extractall(tmp_path / "image")
    assert names == {file for file, _, _ in QUESTION_FILES}
    assert not any("heldout" in name or "sealed" in name for name in names)
    assert open_questions(tmp_path / "image" / "eval" / "datasets" / "golden") == open_questions()
    docker = (ROOT / "forecasting" / "Dockerfile.lambda").read_text(encoding="utf-8")
    assert "COPY eval/datasets/golden ${LAMBDA_TASK_ROOT}/eval/datasets/golden" in docker


def test_the_job_starts_from_the_packed_files_alone(tmp_path):
    """The image's own copy of the code finds its questions and loads every module."""
    package_pipeline_source.build(tmp_path / "s.zip", "abc1234")
    with zipfile.ZipFile(tmp_path / "s.zip") as packed:
        packed.extractall(tmp_path / "image")
    code = ("import agentic_reporting; from agentic_reporting.learning.handler import handler;"
            "assert 'image' in agentic_reporting.__file__; print(handler({'check': 'imports'}))")
    ran = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "image", capture_output=True, text=True,
                         timeout=120)
    assert ran.returncode == 0, ran.stderr
    assert "'ok': True" in ran.stdout


def test_the_switch_is_off_in_every_environment():
    for env in ("dev", "prod"):
        text = (ROOT / "infra" / "envs" / env / "variables.tf").read_text(encoding="utf-8")
        block = text.split('variable "learning_enabled"')[1].split("\n}")[0]
        assert "default     = false" in block


def test_the_file_the_job_may_not_write_is_the_one_with_the_yeses():
    """The name stands in two places, here and in Terraform; the grant itself has its own test there."""
    text = (ROOT / "infra" / "modules" / "app" / "learning.tf").read_text(encoding="utf-8")
    denied = text.split('Sid = "NeverSayYes"')[1].split("]")[1]
    assert f"/learning/{YESES}" in denied
