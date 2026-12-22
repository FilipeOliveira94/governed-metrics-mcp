"""A test-only tool with the full request shape: what GMM-11's `query_metric` will send."""

from __future__ import annotations

import datetime as dt

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.request import Dimensions, Filters, MetricRequest
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool

NAME = "sum_metric"
# In the DuckDB fixture's proof period. The refused requests change these.
ARGUMENTS = {
    "metric": "bioguardia_patrol_minutes",
    "grain": "hour",
    "start_date": "2026-11-30",
    "end_date": "2026-12-13",
}


def register(server: MCPServer, context: ServerContext) -> None:
    def sum_metric(
        metric: Metric,
        grain: Grain,
        start_date: dt.date,
        end_date: dt.date,
        dimensions: Dimensions = (),
        filters: Filters = (),
    ) -> float:
        """The sum of the metric's values over all rows of the answer."""
        request = MetricRequest(metric, grain, start_date, end_date, dimensions, filters)
        rows = context.run_sql(prepare_sql(request, context.catalog, context.dialect))
        return sum(row[-1] or 0 for row in rows)

    add_tool(server, sum_metric)
