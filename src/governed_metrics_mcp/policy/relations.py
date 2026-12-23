"""Checks generated SQL before it runs: one SELECT that reads BioGuardia Gold only (rule 2).

The check at load covers the tables of the semantic models. This one also covers a table inside a
metric's filter or a dimension's expression.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import GOLD_SCHEMA_PREFIX, READ_CATALOG

# Plain names only: `mart$files` is an Iceberg metadata table.
_GOLD_TABLE = re.compile(
    rf"{re.escape(READ_CATALOG)}\.{re.escape(GOLD_SCHEMA_PREFIX)}[a-z0-9_]+\.[a-z0-9_]+"
)


def _reads_gold_only(statement: exp.Expression | None) -> bool:
    if not isinstance(statement, exp.Select):
        return False
    # Functions, files, VALUES and UNNEST are none of these two.
    sources = [node.this for node in statement.find_all(exp.From, exp.Join)]
    if not all(isinstance(source, (exp.Table, exp.Subquery)) for source in sources):
        return False
    # MetricFlow writes at most one WITH, at the top. With that alone, a name without a schema is
    # easy to resolve: every CTE in the main query, and the earlier ones inside a CTE.
    withs = list(statement.find_all(exp.With))
    if any(node.parent is not statement or node.recursive for node in withs):
        return False
    ctes = [cte.alias for node in withs for cte in node.expressions]
    for table in statement.find_all(exp.Table):
        if not all(isinstance(part, exp.Identifier) for part in table.parts):
            return False
        names = [part.name for part in table.parts]
        if len(names) == 1:
            inside = table.find_ancestor(exp.CTE)
            visible = ctes[: ctes.index(inside.alias)] if inside else ctes
            if names[0] not in visible:
                return False
        elif len(names) != 3 or not _GOLD_TABLE.fullmatch(".".join(names)):
            return False
    return True


def tables_read(sql: str, dialect: Dialect) -> frozenset[str]:
    """The Gold tables, as `catalog.schema.table`, of SQL that passed `check_relations`."""
    tables = sqlglot.parse_one(sql, dialect=dialect.value).find_all(exp.Table)
    # A name in one part is a CTE.
    return frozenset(".".join(p.name for p in t.parts) for t in tables if len(t.parts) > 1)


def output_columns(sql: str, dialect: Dialect) -> tuple[str, ...]:
    """The names of the columns the SQL returns, in their order."""
    return tuple(sqlglot.parse_one(sql, dialect=dialect.value).named_selects)


def check_relations(sql: str, dialect: Dialect) -> None:
    """Raise `Refusal` unless the SQL is one SELECT on `iceberg_readonly.bioguardia_*` tables."""
    try:
        statements = sqlglot.parse(sql, dialect=dialect.value)
    except SqlglotError:
        statements = []
    if len(statements) != 1 or not _reads_gold_only(statements[0]):
        # The table is not named (rule 2).
        raise Refusal(
            "gold-only",
            "This metric's definition reads data outside BioGuardia Gold, so it cannot be"
            " answered. Another request for the same metric will not help.",
        )
