"""The data tools of the two arms: the real server, and one SQL tool on the tables it reads.

The SQL tool exists only here, never in the server (rule 1). It has the server's own limits for
rows, time and scan (rule 4), and no required time range.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import pathlib
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol, Self

from mcp import Client, MCPError
from pydantic import ValidationError

from governed_metrics_mcp.policy.audit import AuditLog, Outcome
from governed_metrics_mcp.policy.limits import LIMITS, Limit, LimitHit, Limits
from governed_metrics_mcp.semantic.manifest import READ_CATALOG
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import RunSql, ServerContext
from governed_metrics_mcp.server.tools import TOOLS
from harness.sql_guard import SqlRefused, guarded

SQL_TOOL = "run_sql"
# About the longest answer of the governed tools: 5,000 rows with four dimensions. SQL can also put
# megabytes in one row, and the next request would carry them all.
MAX_CHARACTERS = 700_000
_MOST_OF_AN_ERROR = 4_000
_ADVICE = "Group the rows, filter them or ask for a shorter period."


class PlatformFailure(Exception):
    """The data platform or the server failed. Not a mistake of the model."""


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
    # The server's refusal, from its audit log.
    rule: str | None = None


class Arm(Protocol):
    @property
    def tools(self) -> list[dict[str, Any]]: ...

    async def call(self, name: str, arguments: Any) -> ToolResult: ...


# --- governed


class GovernedArm:
    """The server itself, through an MCP client in this process."""

    def __init__(self, client: Client, tools: list[dict[str, Any]], audit: pathlib.Path) -> None:
        self._client, self._audit = client, audit
        self.tools = tools

    @classmethod
    @contextlib.asynccontextmanager
    async def open(cls, context: ServerContext, audit: pathlib.Path) -> AsyncIterator[Self]:
        server = create_server(context, TOOLS, AuditLog(audit))
        try:
            async with Client(server) as client:
                tools = [
                    {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                    for t in (await client.list_tools()).tools
                ]
                yield cls(client, tools, audit)
        except BaseExceptionGroup as group:
            # The client wraps an error of the caller, which is not about the client.
            error: BaseException = group
            while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
                [error] = error.exceptions
            raise error from error.__cause__

    async def call(self, name: str, arguments: Any) -> ToolResult:
        lines = len(self._audit_lines())
        try:
            result = await self._client.call_tool(name, arguments)
        except ValidationError:
            # The client turned it down, so it never reached the server.
            return ToolResult("The arguments have to be one JSON object.", is_error=True)
        except MCPError as exc:
            is_error, text = True, exc.error.message
        else:
            is_error = bool(result.is_error)
            text = "\n".join(block.text for block in result.content if block.type == "text")
        entries = [json.loads(line) for line in self._audit_lines()[lines:]]
        if not entries or entries[-1]["outcome"] == Outcome.FAILED:
            raise PlatformFailure("the server failed")
        return ToolResult(text, is_error, entries[-1]["rule"])

    def _audit_lines(self) -> list[str]:
        return self._audit.read_text(encoding="utf-8").splitlines()


# --- baseline


class _WithNames:
    """A connection or cursor that also keeps the column names, which the server's runners drop."""

    def __init__(self, inner: Any, names: list[str]) -> None:
        self._inner, self._names = inner, names

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def cursor(self, **options: Any) -> _WithNames:
        return _WithNames(self._inner.cursor(**options), self._names)

    def execute(self, sql: str) -> _WithNames:
        self._inner.execute(sql)
        return self

    def fetchall(self) -> Sequence[Any]:
        rows = self._inner.fetchall()
        self._names[:] = [column[0] for column in self._inner.description]
        return rows


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    description: str = ""


@dataclass(frozen=True)
class GoldTable:
    """A table the baseline may read, as `schema.table`."""

    name: str
    columns: tuple[Column, ...]
    description: str = ""


# What the driver raises for a mistake in the SQL. Any other error is the platform's.
Describe = Callable[[Exception], str | None]


class BaselineArm:
    def __init__(
        self,
        make_runner: Callable[[Callable[[Any], Any]], RunSql],
        dialect: str,
        tables: Sequence[GoldTable],
        describe: Describe,
        limits: Limits = LIMITS,
    ) -> None:
        """`make_runner` builds one of the server's runners on a connection that it passes through
        the function it is given."""
        self._names: list[str] = []
        self._run = make_runner(lambda connection: _WithNames(connection, self._names))
        self._dialect, self._describe, self._limits = dialect, describe, limits
        self._tables = frozenset(table.name for table in tables)
        self.tools = [
            {
                "name": SQL_TOOL,
                "description": _description(dialect, tables, limits),
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"sql": {"type": "string"}},
                    "required": ["sql"],
                },
            }
        ]

    async def call(self, name: str, arguments: Any) -> ToolResult:
        sql = arguments.get("sql") if isinstance(arguments, Mapping) else None
        if name != SQL_TOOL:
            return ToolResult("There is no such tool.", is_error=True)
        if not isinstance(sql, str) or len(arguments) != 1:
            return ToolResult("Give the query as text in `sql`, and nothing else.", is_error=True)
        try:
            checked = guarded(sql, self._dialect, self._tables, self._limits.max_rows)
            rows = self._run(checked)
        except SqlRefused as exc:
            return ToolResult(str(exc), is_error=True)
        except LimitHit as hit:
            return ToolResult(_over(hit.limit, hit.limits), is_error=True)
        except Exception as exc:
            text = self._describe(exc)
            if text is None:
                raise PlatformFailure(f"the query failed with {type(exc).__name__}") from None
            # It can quote a value of any length.
            return ToolResult(text[:_MOST_OF_AN_ERROR], is_error=True)
        if len(rows) > self._limits.max_rows:
            return ToolResult(_over(Limit.ROWS, self._limits), is_error=True)
        lines = ",\n".join(
            json.dumps([_cell(value) for value in row], ensure_ascii=False) for row in rows
        )
        head = json.dumps({"columns": self._names, "row_count": len(rows)}, ensure_ascii=False)
        text = f'{head[:-1]}, "rows": [\n{lines}]}}'
        if len(text) > MAX_CHARACTERS:
            return ToolResult(
                f"The result has more than {MAX_CHARACTERS:,} characters, so none is shown."
                f" {_ADVICE}",
                is_error=True,
            )
        return ToolResult(text)


def _cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dt.date | dt.datetime | dt.time):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return [_cell(item) for item in value]
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float) and value - value == 0:
        return value
    # Not a number, infinity, an interval: JSON has none of these.
    return str(value)


def _over(limit: Limit, limits: Limits) -> str:
    match limit:
        case Limit.ROWS:
            return f"The result has more than {limits.max_rows:,} rows, so none is shown. {_ADVICE}"
        case Limit.TIMEOUT:
            return f"The query was stopped after {limits.timeout_seconds:g} seconds. {_ADVICE}"
        case Limit.SCAN:
            size = limits.max_scan_bytes / 1_000_000_000
            return f"The query was stopped: it read more than {size:g} GB. {_ADVICE}"
    raise ValueError(limit)


def _description(dialect: str, tables: Sequence[GoldTable], limits: Limits) -> str:
    names = {"trino": "Trino", "duckdb": "DuckDB"}
    size = limits.max_scan_bytes / 1_000_000_000
    parts = [
        f"Run one read-only SELECT statement in {names[dialect]} SQL and get its rows. It can read"
        f" the tables below, each by its full name, {READ_CATALOG}.<schema>.<table>. A result of"
        f" more than {limits.max_rows:,} rows or {MAX_CHARACTERS:,} characters, a query over"
        f" {limits.timeout_seconds:g} seconds and one that reads more than {size:g} GB are errors."
    ]
    for table in tables:
        lines = [f"{READ_CATALOG}.{table.name}"]
        if table.description:
            lines.append(table.description)
        lines += [
            f"- {c.name} {c.type}" + (f": {c.description}" if c.description else "")
            for c in table.columns
        ]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def gold_only(description: str) -> str:
    """A dbt description without the sentences about the layers that nobody here can read."""
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(description.split()))
    return " ".join(s for s in sentences if not re.search(r"bronze|silver", s, re.IGNORECASE))
