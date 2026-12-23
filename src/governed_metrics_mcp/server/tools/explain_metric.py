"""`explain_metric`: the definition, SQL and lineage behind a number. It runs nothing."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer

from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.relations import tables_read
from governed_metrics_mcp.policy.request import Dimensions, Filters, MetricRequest
from governed_metrics_mcp.semantic.catalog import MetricInfo
from governed_metrics_mcp.semantic.lineage import Lineage
from governed_metrics_mcp.semantic.published import Build
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool


@dataclass(frozen=True)
class MetricExplanation:
    build: Build
    definition: MetricInfo
    sql: str
    lineage: Lineage


def register(server: MCPServer, context: ServerContext) -> None:
    catalog, dialect = context.catalog, context.dialect

    def explain_metric(
        metric: Metric,
        grain: Grain,
        start_date: dt.date,
        end_date: dt.date,
        dimensions: Dimensions = (),
        filters: Filters = (),
    ) -> MetricExplanation:
        """What stands behind a metric's values for one request: definition, SQL and lineage.

        The SQL is not run, so this returns no values and no data date: `build` says when the
        definitions were published, not how recent the data is. The SQL is for reading: no tool
        accepts SQL. Its LIMIT is one row more than an answer may have.

        `lineage.models` are the Gold models the values come from; `read_directly` marks the ones
        this SQL reads. `lineage.outside_gold` counts the other tables those models are built from,
        without naming them; it does not count what is further upstream.
        """
        request = MetricRequest(metric, grain, start_date, end_date, dimensions, filters)
        sql = prepare_sql(request, catalog, dialect)
        lineage = catalog.lineage.behind(tables_read(sql, dialect))
        return MetricExplanation(catalog.build, catalog.metrics[metric], sql, lineage)

    add_tool(server, explain_metric)
