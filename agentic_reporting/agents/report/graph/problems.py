"""Why a section fails its check, section by section, for the repair and for the reviewer."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.graph.state import ReportState


def _citation_problems(c: dict[str, Any]) -> list[str]:
    return ([f"{t} (not cited)" for t in c.get("uncited", [])]
            + [f"citation {b} does not match its fact" for b in c.get("bad_citations", [])])


def section_problems(c: dict[str, Any]) -> list[str]:
    """Everything a repair is told: numbers, citations, then the skill's own rules."""
    return [*c["unsupported"], *_citation_problems(c), *c.get("skill_problems", [])]


def unsupported_by_section(state: ReportState) -> dict[str, list[str]]:
    """Numbers that match no fact, by section."""
    return {sid: c["unsupported"] for sid, c in state.get("checks", {}).items()
            if c["unsupported"]}


def failing_by_section(state: ReportState) -> dict[str, list[str]]:
    """Every reason a section fails: unsupported, uncited, or a citation that lies."""
    return {sid: section_problems(c) for sid, c in state.get("checks", {}).items() if not c["ok"]}


def citation_problems_by_section(state: ReportState) -> dict[str, list[str]]:
    """Uncited numbers and citations that do not match their fact."""
    return {sid: p for sid, c in state.get("checks", {}).items() if (p := _citation_problems(c))}


def skill_problems_by_section(state: ReportState) -> dict[str, list[str]]:
    """The rules of a skill's checks.yaml that a section's text breaks (empty for a plain spec)."""
    return {sid: c["skill_problems"] for sid, c in state.get("checks", {}).items()
            if c.get("skill_problems")}


def warnings_by_section(state: ReportState) -> dict[str, list[str]]:
    """Attribution hints for the reviewer: true numbers whose column or row is not named."""
    return {sid: c["warnings"] for sid, c in state.get("checks", {}).items()
            if c.get("warnings")}
