"""How the product reads a question or a split with the specs of one folder. Code only, no model.

    reader = SpecReader(root, db)
    reader.question("What was our profit from Bikes?")
    # metric: total_gross_margin
    # filter: DimProductCategory.EnglishProductCategoryName = Bikes (product category)
    # sql: SELECT ROUND(SUM(...

A wrong word or a wrong column in a spec shows in this text, so a test case can check it with plain words.
"""

from __future__ import annotations

from functools import cached_property
from pathlib import Path

from agentic_reporting.agents.investigation.dims import catalogue
from agentic_reporting.agents.sales_chat.sql_compile import compile_sql
from agentic_reporting.data.schema_graph import LinkResult, build_schema_graph, link
from agentic_reporting.data.values import build_value_index, filters_from


class SpecReader:
    """Reads questions with ``specs/`` of the repo copy at ``root``. Make a new one after a change."""

    def __init__(self, root: Path, db: Path) -> None:
        self.specs, self.db = root / "specs", db

    @cached_property
    def _graph(self):
        return build_schema_graph(self.db, self.specs / "metrics.yaml")

    @cached_property
    def _values(self):
        return build_value_index(self.db, self._graph, self.specs / "entities.yaml")

    def question(self, text: str) -> str:
        """The metric, the filters, the groups and the SQL that code takes from a question."""
        matches = self._values.match(text)
        filters = filters_from(matches)
        linked = link(text, self._graph, filter_columns=[one["column"] for one in filters],
                      explained_words=self._values.explained(matches))
        linked.filters = filters
        if not linked.metrics:
            return "metric: none"
        return "\n".join(_lines(linked))

    def cut(self, name: str) -> str:
        """The label and the column of one split in ``specs/investigate.yaml``."""
        found = [cut for cut in catalogue(self.specs / "investigate.yaml") if cut.name == name]
        if not found:
            return f"cut: {name} is not in the list"
        return f"cut: {name}\nlabel: {found[0].label}\ncolumn: {found[0].column}"


def _lines(linked: LinkResult) -> list[str]:
    lines = [f"metric: {linked.metrics[0]}"]
    lines += [f"filter: {one['column']} = {', '.join(one['values'])} ({one['label']})"
              for one in linked.filters]
    lines += [f"group: {group['column']}" for group in linked.dimensions]
    return [*lines, "sql: " + " ".join(compile_sql(linked).split())]
