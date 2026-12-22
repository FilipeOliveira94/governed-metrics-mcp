"""The v0.0 proof of `query_metric` (GMM-6), registered only by the test launcher.

It has no row limit, timeout or audit log yet (GMM-9, GMM-10). GMM-11 replaces it, and its
one-metric enums with the allowlist's.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.policy import allowlist
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool


# StrEnum, not Literal: a one-value Literal becomes `const` in the tool's input schema.
class Metric(StrEnum):
    PATROL_MINUTES = allowlist.Metric.PATROL_MINUTES.value


class Grain(StrEnum):
    HOUR = allowlist.Grain.HOUR.value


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


def register(server: MCPServer, context: ServerContext) -> None:
    run_sql = context.run_sql
    if run_sql is None:
        raise ValueError("query_metric needs a function that runs SQL")

    def query_metric(
        metric: Metric, grain: Grain, start_date: dt.date, end_date: dt.date
    ) -> MetricAnswer:
        """Values of a governed metric per period, from start_date to end_date, both included.

        Times are local, with no UTC offset. `as_of` is the latest period in the range that has
        data; it is null when the range has none. Periods without data are left out.
        """
        request = MetricRequest(
            allowlist.Metric(metric), allowlist.Grain(grain), start_date, end_date
        )
        sql = prepare_sql(request, context.catalog, context.dialect)
        rows = [MetricRow(metric_time, value) for metric_time, value in run_sql(sql)]
        as_of = max((row.metric_time for row in rows if row.value is not None), default=None)
        note = "No data in this date range." if as_of is None else None
        return MetricAnswer(metric, grain, as_of, rows, note)

    add_tool(server, query_metric)
