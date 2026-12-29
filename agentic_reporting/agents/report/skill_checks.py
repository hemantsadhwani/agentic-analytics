"""A skill's extra rules (``checks.yaml``), run in the check step AFTER the number checker.

    all_sections:
      forbidden_words: [guarantee, guaranteed]
    sections:
      headline:
        required_facts: [sales, margin_pct]
      trend: {}                       # listed on purpose: no extra rules here
      demand_outlook:
        required_facts: [p50]
        hedge: {any_of: [forecast, expected, projected], none_of: [will]}

Rule 1 of skills: **a skill adds checks; the number checker enforces.** There is no key that
switches the number checker off or loosens it, and every model here has ``extra="forbid"``,
so a key such as ``tolerance`` or ``skip_number_check`` fails the load.

* ``forbidden_words``: whole words, any case, that must not appear in any section.
* ``required_facts``: columns the prose must use at least once. "Used" means the number
  checker matched a number in the text to a fact of that column (``sales[0]``), after it
  verified the model's citation. A citation alone, with no number in the text, does not count.
* ``hedge``: forecast prose must contain at least one ``any_of`` word and no ``none_of`` word.

Problems are plain sentences. They join the number checker's problems, so a section that
breaks a rule gets the same single repair and is shown the same way at the human gate.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class Hedge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    any_of: list[str] = Field(default_factory=list)
    none_of: list[str] = Field(default_factory=list)


class SectionChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required_facts: list[str] = Field(default_factory=list)
    hedge: Hedge | None = None


class AllSections(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forbidden_words: list[str] = Field(default_factory=list)


class SkillChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    all_sections: AllSections = Field(default_factory=AllSections)
    sections: dict[str, SectionChecks]

    @field_validator("sections", mode="before")
    @classmethod
    def _empty_entry(cls, v: Any) -> Any:
        """``trend:`` with nothing after it is an explicit "no extra rules"."""
        return {k: ({} if r is None else r) for k, r in v.items()} if isinstance(v, dict) else v


def load_checks(path: Path, section_ids: list[str]) -> SkillChecks:
    """Validate ``checks.yaml`` and match it to the report: same section ids, both ways."""
    if not path.is_file():
        raise ValueError(f"{path.parent.name}: checks.yaml is missing (list every section, even with {{}})")
    checks = SkillChecks.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    unknown = sorted(set(checks.sections) - set(section_ids))
    missing = [s for s in section_ids if s not in checks.sections]
    if unknown:
        raise ValueError(f"checks.yaml names sections that report.yaml does not have: {unknown}")
    if missing:
        raise ValueError(f"checks.yaml must list every section (use {{}} for none): missing {missing}")
    return checks


def has_word(text: str, word: str) -> bool:
    """Whole word (or phrase), any case: ``will`` is in "Sales will rise", not in "goodwill"."""
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE) is not None


def skill_problems(checks: SkillChecks, sid: str, text: str, matched: dict[str, str]) -> list[str]:
    """Every rule of the skill this section's text breaks, as plain sentences.

    ``matched`` is the number checker's ``{token: fact_key}`` for this text."""
    out = [f"skill rule: remove the word '{w}'"
           for w in checks.all_sections.forbidden_words if has_word(text, w)]
    rules = checks.sections.get(sid) or SectionChecks()
    used_columns = {key.partition("[")[0] for key in matched.values()}
    out += [f"skill rule: write at least one number from the {col} column, and cite it"
            for col in rules.required_facts if col not in used_columns]
    if rules.hedge:
        if rules.hedge.any_of and not any(has_word(text, w) for w in rules.hedge.any_of):
            out.append("skill rule: this is a forecast; use one of the words "
                       + ", ".join(f"'{w}'" for w in rules.hedge.any_of))
        out += [f"skill rule: this is a forecast; do not use the word '{w}'"
                for w in rules.hedge.none_of if has_word(text, w)]
    return out
