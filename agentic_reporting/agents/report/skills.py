"""Report skills: one folder holds everything one report needs (ADR-0017).

    skills/<name>/
      SKILL.md       frontmatter (name, description, owner, schedule, audience) + notes for people
      report.yaml    title, description, db, style, sections; a section names files, not text
      sql/           one query per section; _period.sql is included by the others
      prompts/       style.md (rules every section shares) + one prompt per section
      checks.yaml    extra rules the check step enforces (skill_checks.py)
      golden.json    what the golden eval expects
      CHANGELOG.md   one line per change

Two rules:

* **Only files under ``prompts/`` reach the model.** ``SKILL.md`` is for people and the catalog.
* **A skill is data, not code.** No Python inside a skill; it can add checks, never loosen one.

``load_skill`` reads the files and returns the SAME ``ReportSpec`` a plain YAML spec gives, so
the SQL guard, ``extra="forbid"`` and every later step apply unchanged. ``catalog`` reads only
the frontmatter of each ``SKILL.md``, so listing skills stays cheap.

SQL files may use two directives. Any other ``{{ ... }}`` is an error; new ones go in
``DIRECTIVES``.

* ``{{ include: _period.sql }}`` pastes a file from the skill's ``sql/`` folder, else from
  ``skills/_shared/sql/``. Included text is not expanded again, so includes do not nest.
* ``{{ metric: total_sales }}`` pastes a governed metric's SQL expression from
  ``specs/metrics.yaml``, in brackets. The report and the chatbot then read one definition.
  The expression names its table in full (``FactSales.SalesAmount``), so the query must read
  that table without an alias; ``tests/agents/report/test_skill_lint.py`` runs every query to prove it.

The version hashes every file in the skill folder, each ``_shared`` file it includes, and the
expression of each metric it uses (not the rest of ``metrics.yaml``).

    python -m agentic_reporting.agents.report.skills list
    python -m agentic_reporting.agents.report.skills show monthly-business-review
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from agentic_reporting.agents.report.skill_checks import SkillChecks, load_checks
from agentic_reporting.data.spec import ReportSpec

SKILLS_ROOT = Path("skills")          # relative to where you run, like specs/ and samples/
SHARED = "_shared"
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_INCLUDE_RE = re.compile(r"^[A-Za-z0-9_.-]+\.sql$")      # a plain file name, no folders
DIRECTIVE_RE = re.compile(r"\{\{\s*([a-z_]+)\s*:\s*([^{}]*?)\s*\}\}")


class SkillError(ValueError):
    """A skill folder is missing a file, names a file it may not, or uses an unknown directive."""


class SkillCard(BaseModel):
    """The ``SKILL.md`` frontmatter: what the catalog shows. Nothing here reaches the model.

    ``kind``: ``report`` (the default: ``report.yaml``, SQL, prompts, a golden report) or
    ``playbook`` (procedural know-how a code path runs, ADR-0035: ``skills/investigate-a-change``;
    loaded by ``investigation.playbook``, never run as a report)."""
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    owner: str
    schedule: str
    audience: str
    kind: Literal["report", "playbook"] = "report"


@dataclass
class Skill:
    name: str
    path: Path
    card: SkillCard
    spec: ReportSpec
    checks: SkillChecks
    version: str
    used: set[Path] = field(default_factory=set)      # every file the loader read
    metrics: dict[str, list[str]] = field(default_factory=dict)   # section id -> metrics used


@dataclass
class _Ctx:
    """What a directive needs, and what it records: files read, metrics used (all and per
    section), and the governed metrics, loaded once when the first ``metric`` is met."""
    skill: Path
    root: Path
    used: set[Path]
    expressions: dict[str, str] = field(default_factory=dict)     # metric name -> expression
    section: list[str] = field(default_factory=list)              # metrics of this section
    governed: dict[str, Any] | None = None


# ------------------------------------------------------------------ catalog
def read_card(skill_md: Path) -> SkillCard:
    """Parse only the frontmatter: the lines between the first two ``---`` lines."""
    lines: list[str] = []
    with skill_md.open(encoding="utf-8") as f:
        if f.readline().strip() != "---":
            raise SkillError(f"{skill_md}: must start with a '---' frontmatter block")
        for line in f:
            if line.strip() == "---":
                return SkillCard.model_validate(yaml.safe_load("".join(lines)) or {})
            lines.append(line)
    raise SkillError(f"{skill_md}: the frontmatter block is not closed with '---'")


def _all_folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def _kind(folder: Path) -> str:
    card = folder / "SKILL.md"
    return read_card(card).kind if card.is_file() else "report"


def skill_folders(root: Path = SKILLS_ROOT) -> list[Path]:
    """Every folder under ``root`` that is a REPORT skill (what the Reports page lists and a
    run may name). A name starting with ``_`` is not one; a playbook is not a report."""
    return [p for p in _all_folders(Path(root)) if _kind(p) == "report"]


def playbook_folders(root: Path = SKILLS_ROOT) -> list[Path]:
    """Every playbook skill folder under ``root`` (``kind: playbook`` in its SKILL.md)."""
    return [p for p in _all_folders(Path(root)) if _kind(p) == "playbook"]


def catalog(root: Path | str = SKILLS_ROOT) -> list[SkillCard]:
    """The catalog: frontmatter only, one card per skill folder that has a ``SKILL.md``."""
    return [read_card(d / "SKILL.md") for d in _all_folders(Path(root))
            if (d / "SKILL.md").is_file()]


# ------------------------------------------------------------------ files
def skill_dir(name_or_path: str | Path, root: Path | str = SKILLS_ROOT) -> Path:
    """``monthly-business-review`` -> ``skills/monthly-business-review``; a folder path is kept."""
    p = Path(name_or_path)
    if not p.is_dir():
        if not _NAME_RE.match(str(name_or_path)):
            raise SkillError(f"no skill folder {str(name_or_path)!r}")
        p = Path(root) / str(name_or_path)
    if not (p / "report.yaml").is_file():
        raise SkillError(f"no skill at {p} (it needs a report.yaml)")
    return p


def safe_file(skill: Path, ref: Any, folder: str) -> Path:
    """Resolve a reference like ``sql/headline.sql``. It must stay inside ``<skill>/<folder>/``:
    no absolute path, no ``..``, and the file must exist."""
    if not isinstance(ref, str) or not ref.strip():
        raise SkillError(f"{skill.name}: expected a file path under {folder}/, got {ref!r}")
    rel = Path(ref)
    if rel.is_absolute() or ref.startswith(("/", "\\")) or ".." in rel.parts:
        raise SkillError(f"{skill.name}: {ref!r} must be a relative path inside the skill, without '..'")
    if not rel.parts or rel.parts[0] != folder or len(rel.parts) < 2:
        raise SkillError(f"{skill.name}: {ref!r} must be a file under {folder}/")
    path = (skill / rel).resolve()
    if not path.is_relative_to((skill / folder).resolve()):
        raise SkillError(f"{skill.name}: {ref!r} points outside {folder}/")
    if not path.is_file():
        raise SkillError(f"{skill.name}: {ref!r} does not exist")
    return path


def read(path: Path, ctx: _Ctx) -> str:
    """Read a text file (universal newlines, so Windows and Linux read the same text)."""
    ctx.used.add(path.resolve())
    return path.read_text(encoding="utf-8")


# ------------------------------------------------------------------ directives
def include(arg: str, ctx: _Ctx) -> str:
    """``{{ include: _period.sql }}``: the file's text from ``<skill>/sql/``, else ``_shared/sql/``.
    Included text is not expanded again, so includes do not nest."""
    if not _INCLUDE_RE.match(arg):
        raise SkillError(f"{ctx.skill.name}: include {arg!r} must be a plain .sql file name")
    for folder in (ctx.skill / "sql", ctx.root / SHARED / "sql"):
        path = folder / arg
        if path.is_file():
            text = read(path, ctx).strip()
            if "{{" in text or "}}" in text:
                raise SkillError(f"{ctx.skill.name}: {arg} is included, so it may not use {{{{ }}}}")
            return text
    raise SkillError(f"{ctx.skill.name}: include {arg!r} not found in sql/ or {SHARED}/sql/")


def metric(arg: str, ctx: _Ctx) -> str:
    """``{{ metric: total_sales }}``: the metric's expression from ``specs/metrics.yaml``, in
    brackets so it is safe inside any arithmetic. Read with the chatbot's own loader."""
    if ctx.governed is None:
        from agentic_reporting.data.schema_graph import load_metrics
        ctx.governed = {m.name: m for m in load_metrics()}
    m = ctx.governed.get(arg)
    if m is None:
        raise SkillError(f"{ctx.skill.name}: unknown metric {arg!r}; the governed metrics are "
                         "in specs/metrics.yaml")
    ctx.expressions[arg] = m.expression
    if arg not in ctx.section:
        ctx.section.append(arg)
    return f"({m.expression})"


DIRECTIVES: dict[str, Callable[[str, _Ctx], str]] = {"include": include, "metric": metric}


def expand(text: str, ctx: _Ctx) -> str:
    """Replace every ``{{ name: arg }}`` with what its directive returns; refuse anything else."""
    def one(m: re.Match[str]) -> str:
        name, arg = m.group(1), m.group(2)
        if name not in DIRECTIVES:
            raise SkillError(f"{ctx.skill.name}: unknown directive {{{{ {name}: ... }}}}; "
                             f"known: {', '.join(DIRECTIVES)}")
        return DIRECTIVES[name](arg, ctx)

    out = DIRECTIVE_RE.sub(one, text)
    leftover = DIRECTIVE_RE.sub("", text)
    if "{{" in leftover or "}}" in leftover:
        raise SkillError(f"{ctx.skill.name}: a '{{{{' or '}}}}' is not a valid directive")
    return out


# ------------------------------------------------------------------ load
def join_prompt(own: str, style: str) -> str:
    """A section's final prompt: its own text, a blank line, then the shared style rules."""
    return f"{own.strip()}\n\n{style.strip()}" if style.strip() else own.strip()


def resolve_section(sec: Any, ctx: _Ctx, style: str) -> Any:
    """Swap the file references of one section for the files' text. Everything else is kept
    as written, for ``SectionSpec`` to validate."""
    if not isinstance(sec, dict):
        return sec
    out = dict(sec)
    ctx.section = []
    if "sql" in out:
        out["sql"] = expand(read(safe_file(ctx.skill, out["sql"], "sql"), ctx), ctx)
    if "prompt" in out:
        out["prompt"] = join_prompt(read(safe_file(ctx.skill, out["prompt"], "prompts"), ctx), style)
    return out


def skill_version(skill: Path, shared: set[Path] | None = None,
                  expressions: dict[str, str] | None = None) -> str:
    """sha256 over every file in the skill folder, each ``_shared`` file it included, and the
    expression of each metric it uses: sorted by label, each one's label, length and bytes,
    with CRLF made LF (same hash on Windows and Linux). An edit to a metric the skill does
    not use leaves the version alone."""
    entries = {p.relative_to(skill).as_posix(): p.read_bytes()
               for p in skill.rglob("*") if p.is_file()}
    entries |= {f"{SHARED}/sql/{p.name}": p.read_bytes() for p in shared or set()}
    entries |= {f"metric:{n}": e.encode() for n, e in (expressions or {}).items()}
    h = hashlib.sha256()
    for label in sorted(entries):
        data = entries[label].replace(b"\r\n", b"\n")
        h.update(f"{label}\n{len(data)}\n".encode())
        h.update(data)
    return h.hexdigest()


def load_skill(name_or_path: str | Path, root: Path | str = SKILLS_ROOT) -> Skill:
    """Load one skill: its ``ReportSpec`` (files resolved, includes expanded, style added),
    its checks and its version. Raises ``SkillError`` or ``pydantic.ValidationError``."""
    path = skill_dir(name_or_path, root)
    ctx = _Ctx(skill=path, root=path.parent, used=set())     # _shared/ sits beside the skill
    card = read_card(path / "SKILL.md")
    if card.name != path.name:
        raise SkillError(f"SKILL.md name {card.name!r} must equal its folder name {path.name!r}")
    raw = yaml.safe_load(read(path / "report.yaml", ctx)) or {}
    if not isinstance(raw, dict):
        raise SkillError(f"{path.name}: report.yaml must be a mapping")
    style_ref = raw.pop("style", None)
    style = read(safe_file(path, style_ref, "prompts"), ctx) if style_ref else ""
    sections, metrics = [], {}
    for sec in raw.get("sections") or []:
        sections.append(resolve_section(sec, ctx, style))
        if isinstance(sec, dict):
            metrics[str(sec.get("id"))] = list(ctx.section)
    spec = ReportSpec.model_validate({**raw, "sections": sections})
    checks = load_checks(path / "checks.yaml", [s.id for s in spec.sections])
    shared = {p for p in ctx.used if not p.is_relative_to(path.resolve())}
    return Skill(name=card.name, path=path, card=card, spec=spec, checks=checks,
                 version=skill_version(path, shared, ctx.expressions), used=ctx.used,
                 metrics=metrics)


# ------------------------------------------------------------------ CLI
def _show(skill: Skill) -> None:
    print(f"skill {skill.name}  version sha256:{skill.version[:12]}  ({skill.path})")
    print(f"  {skill.spec.title} · db {skill.spec.db or '-'} · owner {skill.card.owner} · "
          f"schedule {skill.card.schedule}")
    for s in skill.spec.sections:
        src = (f"{s.source.tool} {s.source.args}" if s.source
               else f"sql ({len(s.sql.splitlines())} lines after includes)")
        rules = skill.checks.sections.get(s.id)
        extra = ", ".join(k for k, v in (rules.model_dump() if rules else {}).items() if v) or "none"
        governed = ", ".join(skill.metrics.get(s.id, [])) or "none"
        print(f"  - {s.id:<16} {s.kind:<9} max {s.max_words:>3} words · {src}")
        print(f"      governed metrics: {governed} · extra checks: {extra}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agentic_reporting.agents.report.skills",
                                 description="List report skills, or show one resolved.")
    ap.add_argument("--root", default=str(SKILLS_ROOT), help="skills folder (default: skills)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="the catalog: frontmatter of every skill")
    show = sub.add_parser("show", help="one skill's resolved sections and version")
    show.add_argument("name")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        cards = catalog(args.root)
        for c in cards:
            print(f"{c.name:<28} {c.schedule:<28} {c.owner:<16} {c.description}")
        if not cards:
            print(f"(no skills in {args.root})")
        return 0
    try:
        _show(load_skill(args.name, args.root))
    except (SkillError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
