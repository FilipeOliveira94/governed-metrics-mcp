"""The v0.0 proof server: one `query_metric` tool (GMM-6).

It has no row limit, timeout or audit log yet (GMM-9, GMM-10), so nothing here connects to a
warehouse: the caller passes in the function that runs the SQL, and only the test launcher does.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from governed_metrics_mcp.semantic.engine import HOUR_GROUP_BY, Dialect, MetricCompiler

RunSql = Callable[[str], Sequence[tuple[dt.datetime, float | None]]]


# StrEnum, not Literal: a one-value Literal becomes `const` in the tool's input schema.
class Metric(StrEnum):
    PATROL_MINUTES = "bioguardia_patrol_minutes"


class Grain(StrEnum):
    HOUR = "hour"


GROUP_BY = {Grain.HOUR: HOUR_GROUP_BY}


@dataclass(frozen=True)
class MetricRow:
    metric_time: dt.datetime
    value: float | None


@dataclass(frozen=True)
class MetricAnswer:
    metric: Metric
    grain: Grain
    as_of: dt.datetime | None
    rows: list[MetricRow]
    note: str | None = None


def create_server(compiler: MetricCompiler, run_sql: RunSql, dialect: Dialect) -> MCPServer:
    """An MCP server that answers from the rows `run_sql` returns for the compiler's SQL."""
    # At the SDK's default level (INFO), MetricFlow logs every step of every query to stderr.
    server = MCPServer("governed-metrics-mcp", log_level="WARNING")

    @server.tool()
    def query_metric(
        metric: Metric, grain: Grain, start_date: dt.date, end_date: dt.date
    ) -> MetricAnswer:
        """Values of a governed metric per period, from start_date to end_date, both included.

        Times are local, with no UTC offset. `as_of` is the latest period in the range that has
        data; it is null when the range has none. Periods without data are left out.
        """
        if end_date < start_date:
            raise ToolError("end_date is before start_date: send the earlier date as start_date")
        sql = compiler.compile_sql(
            [metric],
            [GROUP_BY[grain]],
            dt.datetime.combine(start_date, dt.time.min),
            dt.datetime.combine(end_date, dt.time(23, 59, 59)),
            dialect,
        )
        rows = [MetricRow(metric_time, value) for metric_time, value in run_sql(sql)]
        as_of = max((row.metric_time for row in rows if row.value is not None), default=None)
        note = "No data in this date range." if as_of is None else None
        return MetricAnswer(metric, grain, as_of, rows, note)

    return server
