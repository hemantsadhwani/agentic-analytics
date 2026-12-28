"""Is a value in a query a whole number, a real number or text? Known before the query runs.

    kinds = Kinds(query, {"orderquantity": "whole", "salesamount": "real"})
    kinds.of(node)                      # "whole", "real", "text", or None when it is not clear

SQLite decides by the value: 7 / 2 is 3, and 7.0 / 2 is 3.5. Postgres decides by the column type, and its
sum of large whole numbers is no longer one. So the translation (``postgres_sql``) must know the kind
where the two differ, and it refuses the query when the kind is not clear.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from sqlglot import exp

WHOLE, REAL, TEXT = "whole", "real", "text"

_TRUE_OR_FALSE = (exp.Predicate, exp.Connector, exp.Not, exp.Boolean)
_ALWAYS = {
    **dict.fromkeys((exp.Count, exp.RowNumber, exp.Rank, exp.DenseRank, exp.Ntile, exp.Length,
                     exp.StrPosition), WHOLE),
    **dict.fromkeys((exp.Avg, exp.Round, exp.PercentRank, exp.CumeDist), REAL),
    **dict.fromkeys((exp.TimeToStr, exp.Date, exp.Substring, exp.Upper, exp.Lower, exp.Trim, exp.Replace,
                     exp.DPipe, exp.Concat, exp.GroupConcat), TEXT),
}
_AS_INSIDE = (exp.Paren, exp.Neg, exp.Abs, exp.Sum, exp.Min, exp.Max, exp.Lag, exp.Lead, exp.FirstValue,
              exp.LastValue, exp.Window, exp.Filter, exp.Distinct, exp.Alias, exp.Nullif)
_ARITHMETIC = (exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod)
_WHOLE_TYPES = {exp.DType.INT, exp.DType.BIGINT, exp.DType.SMALLINT, exp.DType.TINYINT}
_REAL_TYPES = {exp.DType.DOUBLE, exp.DType.FLOAT}


def is_true_or_false(node: exp.Expression) -> bool:
    """SQLite gives 1 or 0 here, Postgres true or false."""
    return isinstance(node.unnest(), _TRUE_OR_FALSE)


def type_kind(cast: exp.Cast) -> str | None:
    """What a ``CAST`` makes."""
    if cast.to.this in _WHOLE_TYPES:
        return WHOLE
    if cast.to.this in _REAL_TYPES:
        return REAL
    return TEXT if cast.to.this in exp.DataType.TEXT_TYPES else None


class Kinds:
    """The kinds of one query's values. ``columns``: the kind of each table column, by its name."""

    def __init__(self, query: exp.Expression, columns: Mapping[str, str | None]) -> None:
        self._columns = columns
        self._named: dict[str, list[exp.Expression]] = {}
        self._assumed: dict[str, str | None] = {}       # a name while it is worked out
        for alias in query.find_all(exp.Alias):
            self._named.setdefault(alias.alias, []).append(alias.this)

    def of(self, node: exp.Expression) -> str | None:
        kind = type(node)
        if kind in _ALWAYS:
            return _ALWAYS[kind]
        if is_true_or_false(node):
            return WHOLE
        if isinstance(node, exp.Literal):
            return TEXT if node.is_string else WHOLE if node.is_int else REAL
        if isinstance(node, exp.Column):
            return self._of_name(node.name)
        if isinstance(node, exp.Cast):
            return type_kind(node)
        if isinstance(node, _AS_INSIDE):
            inside = node.expressions if isinstance(node, exp.Distinct) else [node.this]
            return self._together(inside)
        if isinstance(node, _ARITHMETIC):
            return self._of_arithmetic(node)
        return self._of_choice(node)

    def _of_name(self, name: str) -> str | None:
        """A name may stand for a column or for a value named in a WITH. All must be of one kind, also a
        value made from the name itself, such as ``sales / 1000 AS sales``."""
        if name in self._assumed:
            return self._assumed[name]
        values = self._named.get(name, [])
        from_itself = [value for value in values if _uses(value, name)]
        self._assumed[name] = None
        found = {self.of(value) for value in values if not _uses(value, name)}
        if name in self._columns:
            found.add(self._columns[name])
        kind = found.pop() if len(found) == 1 else None
        self._assumed[name] = kind
        same = all(self.of(value) == kind for value in from_itself)
        del self._assumed[name]
        return kind if same else None

    def _of_arithmetic(self, node: exp.Expression) -> str | None:
        both = {self.of(node.this), self.of(node.expression)}
        if both == {WHOLE}:
            return WHOLE
        return REAL if REAL in both and TEXT not in both else None

    def _of_choice(self, node: exp.Expression) -> str | None:
        """One of several values, as in CASE or COALESCE; or the one value of a subquery."""
        if isinstance(node, (exp.Subquery, exp.Query)):
            select = node.find(exp.Select)
            return self.of(select.expressions[0]) if select and select.expressions else None
        if isinstance(node, exp.Case):
            choices = [case.args["true"] for case in node.args["ifs"]]
            return self._together([*choices, node.args.get("default")])
        if isinstance(node, exp.If):
            return self._together([node.args["true"], node.args.get("false")])
        if isinstance(node, (exp.Coalesce, exp.Greatest, exp.Least)):
            return self._together([node.this, *node.expressions])
        return None

    def _together(self, values: Iterable[exp.Expression | None]) -> str | None:
        """NULL and 0 go with any number: ``CASE WHEN ... THEN SalesAmount ELSE 0 END`` is real."""
        found = {ZERO if _is_zero(value) else self.of(value) for value in values
                 if value is not None and not isinstance(value, exp.Null)}
        if len(found) > 1:
            found.discard(ZERO)
        kind = found.pop() if len(found) == 1 else None
        return WHOLE if kind == ZERO else kind


ZERO = "zero"


def _is_zero(node: exp.Expression) -> bool:
    return isinstance(node, exp.Literal) and not node.is_string and node.is_int and int(node.name) == 0


def _uses(value: exp.Expression, name: str) -> bool:
    return any(column.name == name for column in value.find_all(exp.Column))
