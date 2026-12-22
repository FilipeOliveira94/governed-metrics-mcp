"""The only way from a request to SQL: every tool calls `prepare_sql`, never the compiler."""

from __future__ import annotations

import datetime as dt

from governed_metrics_mcp.policy.limits import LIMITS, Limits, check_range
from governed_metrics_mcp.policy.relations import check_relations
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.policy.validation import validate, where_filter
from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import METRIC_TIME, Dialect


def prepare_sql(
    request: MetricRequest, catalog: Catalog, dialect: Dialect, limits: Limits = LIMITS
) -> str:
    """The SQL for a request the policy accepts; raises `Refusal` for any other.

    It asks for one row more than the row limit, so `run_request` can tell a full answer from a
    cut one.
    """
    validate(request, catalog)
    check_range(request, catalog.metrics[request.metric], limits)
    sql = catalog.compiler.compile_sql(
        [request.metric],
        [f"{METRIC_TIME}__{request.grain}", *request.dimensions],
        dt.datetime.combine(request.start_date, dt.time.min),
        dt.datetime.combine(request.end_date, dt.time(23, 59, 59)),
        dialect,
        limit=limits.max_rows + 1,
        where=[where_filter(item, dialect) for item in request.filters],
    )
    check_relations(sql, dialect)
    return sql
