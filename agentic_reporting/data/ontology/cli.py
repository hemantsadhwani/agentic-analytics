"""The command: regenerate the files, check them, or build and validate one database's graph."""

from __future__ import annotations

import argparse
from pathlib import Path

from agentic_reporting.data.ontology.files import DEFAULT_OUT, FILES, generated, stale, stats, write_ttl
from agentic_reporting.data.ontology.instances import build_instances, full_graph
from agentic_reporting.data.ontology.validation import validate

DEFAULT_INSTANCES = Path(".agentic_reporting") / "kg"


def _fmt(s: dict[str, int]) -> str:
    return ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in s.items() if v)


def main(argv: list[str] | None = None) -> int:
    """Run the command; 1 when a file is stale or a graph breaks a rule."""
    ap = argparse.ArgumentParser(description="Generate the ontology (OWL, SKOS, SHACL) from the specs; "
                                             "optionally build and validate one database's instances.")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="folder of the committed .ttl files")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 if the files are stale")
    ap.add_argument("--db", help="also build this database's instance graph and validate it with SHACL")
    ap.add_argument("--instances", default=None, help="where to write the instance graph (.ttl)")
    args = ap.parse_args(argv)
    if args.check:
        bad = stale(args.out)
        if bad:
            print("stale (run python -m agentic_reporting.data.ontology): " + ", ".join(bad))
            return 1
        print(f"{args.out}: up to date with specs/")
    else:
        for key, g in generated().items():
            path = write_ttl(g, Path(args.out) / FILES[key])
            print(f"wrote {path}: {_fmt(stats(g))}")
    if args.db:
        abox = build_instances(args.db)
        out = Path(args.instances or DEFAULT_INSTANCES / f"{Path(args.db).stem}.ttl")
        write_ttl(abox, out)
        print(f"wrote {out}: {_fmt(stats(abox))}")
        data = full_graph(args.db)
        v = validate(data)
        print(f"SHACL over {len(data)} triples: " + ("conforms" if v.conforms else
                                                      f"{len(v.violations())} violations"))
        if not v.conforms:
            print(v.text)
            return 1
    return 0
