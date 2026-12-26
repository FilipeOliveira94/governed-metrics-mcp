"""Checks the SQL a model wrote before it runs, and limits its rows (rules 2 and 4).

The database is the first guard: the read-only user on Trino, a closed in-memory DuckDB on the
sample. This one holds the query to the same tables the governed tools read. What runs is written
again from the checked tree, so a query that two parsers read differently cannot slip through.
"""

from __future__ import annotations

import re
from collections.abc import Set

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from governed_metrics_mcp.semantic.manifest import READ_CATALOG

# UNNEST and VALUES read no table. Anything else in a FROM, such as a function or a file, may.
_SOURCES = (exp.Table, exp.Subquery, exp.Unnest, exp.Values)
_TABLE_PARTS = {"this", "db", "catalog", "alias", "joins"}
# Inside a query: a write, a lock, or a statement that sqlglot does not know.
_NEVER = (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Lock, exp.Pivot)


class SqlRefused(Exception):
    """The query may not run. The text goes to the model: it says why and repeats nothing."""


def guarded(sql: str, dialect: str, tables: Set[str], max_rows: int) -> str:
    """The query to run instead of `sql`; `tables` are the ones it may read, as `schema.table`.

    It asks for at most one row more than `max_rows`, so that the caller sees a result that is too
    long instead of a cut one.
    """
    try:
        return _guarded(sql, dialect, tables, max_rows)
    except SqlglotError:
        raise SqlRefused(f"This is not a query that can be read as {dialect} SQL.") from None
    except RecursionError:
        raise SqlRefused("The query is nested too deeply. Write it shorter.") from None


def _guarded(sql: str, dialect: str, tables: Set[str], max_rows: int) -> str:
    # A comment after the last semicolon comes as a statement of its own.
    statements = [
        statement
        for statement in sqlglot.parse(sql, dialect=dialect)
        if statement is not None and not isinstance(statement, exp.Semicolon)
    ]
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
        raise SqlRefused("Send one SELECT statement, with or without WITH, and nothing else.")
    [query] = statements
    _check(query, frozenset(), tables)
    _limit(query, max_rows + 1)
    if dialect == "trino":
        _keep_decimals(query)
    return query.sql(dialect=dialect, comments=False)


def _check(node: exp.Expression, ctes: frozenset[str], tables: Set[str]) -> None:
    """Walk the tree with the CTEs visible at each place: the earlier ones and the outer ones."""
    if isinstance(node, _NEVER):
        raise SqlRefused("Only a plain SELECT may run: no PIVOT, no INTO, no locks, no writes.")
    if isinstance(node, (exp.From, exp.Join)) and not isinstance(node.this, _SOURCES):
        raise SqlRefused("Read only tables, subqueries, UNNEST and VALUES: no other sources.")
    if isinstance(node, exp.Table):
        _check_table(node, ctes, tables)
    with_ = node.args.get("with_")
    if with_ is not None:
        if with_.recursive:
            raise SqlRefused("WITH RECURSIVE is not available.")
        for cte in with_.expressions:
            _check(cte.this, ctes, tables)
            ctes |= {cte.alias.lower()}
    for child in node.iter_expressions():
        if child is not with_:
            _check(child, ctes, tables)


def _check_table(table: exp.Table, ctes: frozenset[str], tables: Set[str]) -> None:
    if any(value for name, value in table.args.items() if name not in _TABLE_PARTS):
        raise SqlRefused("Read a table as it stands: no sampling and no FOR VERSION or TIMESTAMP.")
    names = [part.name.lower() for part in table.parts if isinstance(part, exp.Identifier)]
    if len(names) == len(table.parts):
        if len(names) == 1 and names[0] in ctes:
            return
        if len(names) == 3 and names[0] == READ_CATALOG and ".".join(names[1:]) in tables:
            return
    raise SqlRefused(
        "The query reads something that is not one of the tables in the tool's description. Write"
        f" each table with its full name, {READ_CATALOG}.<schema>.<table>. A WITH name can be read"
        " only after its own definition."
    )


def _keep_decimals(query: exp.Query) -> None:
    """sqlglot writes `DECIMAL '0.95'` as a cast to DECIMAL, which Trino rounds to a whole number.
    The literal has the digits it shows, so the cast has to name them."""
    for cast in query.find_all(exp.Cast):
        value, to = cast.this, cast.to
        if not (to.is_type("decimal") and not to.expressions and value.is_string):
            continue
        if number := re.fullmatch(r"[+-]?(\d*)\.?(\d*)", value.name):
            whole, part = number.groups()
            to.set(
                "expressions",
                [
                    exp.DataTypeParam(this=exp.Literal.number(size))
                    for size in (max(len(whole) + len(part), 1), len(part))
                ],
            )


def _limit(query: exp.Query, most: int) -> None:
    limit = query.args.get("limit")
    options = limit and limit.args.get("limit_options")
    if options and (options.args.get("with_ties") or options.args.get("percent")):
        raise SqlRefused("Limit the rows with a whole number: no WITH TIES and no percentage.")
    if isinstance(limit, exp.Fetch):
        count = limit.args.get("count") or exp.Literal.number(1)
    elif limit is None or limit.expression.name.upper() == "ALL":
        count = exp.Literal.number(most)
    else:
        count = limit.expression
    if not (isinstance(count, exp.Literal) and count.is_int):
        raise SqlRefused("Limit the rows with a whole number.")
    query.set("limit", exp.Limit(expression=exp.Literal.number(min(int(count.name), most))))
