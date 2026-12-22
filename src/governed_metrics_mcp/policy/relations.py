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


def _is_cte(table: exp.Table, ctes: set[str]) -> bool:
    """A name the statement defines itself, used outside its own definition."""
    if len(table.parts) != 1 or table.name not in ctes:
        return False
    parent = table.find_ancestor(exp.CTE)
    while parent is not None:
        if parent.alias == table.name:
            return False
        parent = parent.find_ancestor(exp.CTE)
    return True


def _reads_gold_only(statement: exp.Expression | None) -> bool:
    if not isinstance(statement, exp.Select):
        return False
    # Functions, files, VALUES and UNNEST are none of these two.
    sources = [node.this for node in statement.find_all(exp.From, exp.Join)]
    if not all(isinstance(source, (exp.Table, exp.Subquery)) for source in sources):
        return False
    ctes = {cte.alias for cte in statement.find_all(exp.CTE)}
    for table in statement.find_all(exp.Table):
        if not all(isinstance(part, exp.Identifier) for part in table.parts):
            return False
        name = ".".join(part.name for part in table.parts)
        if not _GOLD_TABLE.fullmatch(name) or len(table.parts) != 3:
            if not _is_cte(table, ctes):
                return False
    return True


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
