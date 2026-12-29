"""Which commit an eval ran on, for its results file. "?" where there is no git."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(*words: str) -> str:
    return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True,
                          check=True).stdout.strip()


def short_commit() -> str:
    """The commit's short name."""
    try:
        return _git("rev-parse", "--short", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return "?"


def full_commit() -> str:
    """The whole commit id, and whether a tracked file differs from it."""
    try:
        changed = _git("status", "--porcelain", "--untracked-files=no")
        return _git("rev-parse", "HEAD") + (" (tracked files modified)" if changed else "")
    except (OSError, subprocess.SubprocessError):
        return "?"
