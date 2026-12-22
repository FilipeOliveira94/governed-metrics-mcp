"""The only way from a request to SQL: every tool calls `prepare_sql`, never the compiler.

GMM-9 adds its limits before the compile.
"""

from __future__ import annotations

import datetime as dt

from governed_metrics_mcp.policy.relations import check_relations
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.policy.validation import validate, where_filter
from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import METRIC_TIME, Dialect


def prepare_sql(request: MetricRequest, catalog: Catalog, dialect: Dialect) -> str:
    """The SQL for a request the policy accepts; raises `Refusal` for any other."""
    validate(request, catalog)
    sql = catalog.compiler.compile_sql(
        [request.metric],
        [f"{METRIC_TIME}__{request.grain}", *request.dimensions],
        dt.datetime.combine(request.start_date, dt.time.min),
        dt.datetime.combine(request.end_date, dt.time(23, 59, 59)),
        dialect,
        where=[where_filter(item, dialect) for item in request.filters],
    )
    check_relations(sql, dialect)
    return sql
