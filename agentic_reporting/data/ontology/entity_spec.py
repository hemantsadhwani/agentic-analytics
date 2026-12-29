"""The entity spec, ``specs/entities.yaml``, read and checked: classes, columns and relations."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting.data.spec_digest import digest
from agentic_reporting.data.values import DEFAULT_ENTITIES

ROOT_CLASS = "BusinessEntity"


@dataclass(frozen=True)
class Relation:
    """A declared link from one entity column to another."""
    prop: str                # local name: inProductSubcategory, hasColour
    child: str               # entity column
    to: str                  # entity column
    functional: bool
    required: bool
    hierarchical: bool       # a broader link (sub-property of skos:broader)


@dataclass
class OntologySpec:
    """The entity spec, read: its classes, which column holds which class, and the relations."""
    classes: dict[str, dict[str, Any]]           # name → label, comment, subclass_of, scheme, columns
    column_class: dict[str, str]                 # entity column → class
    relations: list[Relation] = field(default_factory=list)
    digest: str = ""

    def ancestors(self, cls: str) -> list[str]:
        """The class, then its parents up to the root."""
        out = [cls]
        while (parent := self.classes[out[-1]]["subclass_of"]) is not None:
            out.append(parent)
        return out

    def scheme_of(self, cls: str) -> str:
        """The nearest class, going up, that has a concept scheme (a named list of values)."""
        return next(c for c in self.ancestors(cls) if self.classes[c]["scheme"])

    def common_ancestor(self, classes: set[str]) -> str:
        """The nearest class above all of these."""
        chains = [self.ancestors(c) for c in sorted(classes)]
        return next(c for c in chains[0] if all(c in ch for ch in chains[1:]))

    def properties(self) -> dict[str, dict[str, Any]]:
        """prop → range class, domain classes, functional, hierarchical (one entry per property)."""
        out: dict[str, dict[str, Any]] = {}
        for r in self.relations:
            p = out.setdefault(r.prop, {"range": self.column_class[r.to], "domain": set(),
                                        "functional": True, "hierarchical": r.hierarchical})
            p["domain"].add(self.column_class[r.child])
            p["functional"] = p["functional"] and r.functional
        return out


def _declared_classes(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The classes listed under ``classes:`` in the entity spec, by name."""
    classes: dict[str, dict[str, Any]] = {}
    for declared in data.get("classes", []):
        classes[declared["name"]] = {"label": declared["label"], "comment": declared.get("comment", ""),
                                     "subclass_of": declared.get("subclass_of"),
                                     "scheme": declared.get("scheme"), "columns": []}
    return classes


def _add_entity_classes(classes: dict[str, dict[str, Any]], entities: list[dict[str, Any]]) -> dict[str, str]:
    """Add each entity column to its class (declaring the class if new); return column → class."""
    column_class: dict[str, str] = {}
    for entity in entities:
        cls = entity.get("class")
        parent = entity.get("subclass_of")
        if not cls:
            raise ValueError(f"entity {entity['column']} has no class")
        if cls not in classes:
            classes[cls] = {"label": entity["label"], "comment": "", "subclass_of": parent,
                            "scheme": None, "columns": []}
        elif parent and classes[cls]["subclass_of"] != parent:
            raise ValueError(f"class {cls} declared under {classes[cls]['subclass_of']} and {parent}")
        classes[cls]["columns"].append(entity["column"])
        column_class[entity["column"]] = cls
    return column_class


def _check_class_tree(classes: dict[str, dict[str, Any]]) -> None:
    """Raise unless the classes form one tree under the root class: known parents, no cycle."""
    roots = [name for name, declared in classes.items() if declared["subclass_of"] is None]
    if roots != [ROOT_CLASS]:
        raise ValueError(f"exactly one root class {ROOT_CLASS!r} expected, got {roots}")
    for name, declared in classes.items():
        seen = {name}
        parent = declared["subclass_of"]
        while parent is not None:
            if parent not in classes:
                raise ValueError(f"class {name}: unknown parent class {parent!r}")
            if parent in seen:
                raise ValueError(f"class hierarchy has a cycle at {parent}")
            seen.add(parent)
            parent = classes[parent]["subclass_of"]


def _entity_relations(entity: dict[str, Any], column_class: dict[str, str]) -> list[Relation]:
    """The broader link and the relations one entity declares, each to a known entity column."""
    column = entity["column"]
    if not entity.get("broader") and "broader_required" in entity:
        raise ValueError(f"{column}: broader_required without broader")
    relations = []
    if entity.get("broader"):
        broader = entity["broader"]
        relations.append(Relation(f"in{column_class.get(broader, '?')}", column, broader, True,
                                  bool(entity.get("broader_required", True)), True))
    for declared in entity.get("relations", []):
        relations.append(Relation(declared["property"], column, declared["to"],
                                  bool(declared.get("functional", False)), False, False))
    for relation in relations:
        if relation.to not in column_class:
            raise ValueError(f"{column}: {relation.to} is not an entity column")
    return relations


def _check_schemes_and_properties(spec: OntologySpec) -> None:
    """Raise unless every class has a concept scheme and every property one range and one kind."""
    for cls in spec.column_class.values():
        if not any(spec.classes[ancestor]["scheme"] for ancestor in spec.ancestors(cls)):
            raise ValueError(f"class {cls}: no concept scheme on it or any parent class")
    for prop, summary in spec.properties().items():
        same_prop = [relation for relation in spec.relations if relation.prop == prop]
        ranges = {spec.column_class[relation.to] for relation in same_prop}
        if len(ranges) > 1:
            raise ValueError(f"property {prop} points to several classes: {sorted(ranges)}")
        if summary["hierarchical"] != all(relation.hierarchical for relation in same_prop):
            raise ValueError(f"property {prop} is both a hierarchy and a relation")


def load_spec(path: str | Path = DEFAULT_ENTITIES) -> OntologySpec:
    """The entity spec as classes, column → class and relations; raises on an inconsistent spec."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    classes = _declared_classes(data)
    entities = data.get("entities", [])
    column_class = _add_entity_classes(classes, entities)
    _check_class_tree(classes)
    spec = OntologySpec(classes, column_class, digest=digest(data))
    for entity in entities:
        spec.relations.extend(_entity_relations(entity, column_class))
    _check_schemes_and_properties(spec)
    return spec
