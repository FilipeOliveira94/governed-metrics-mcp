"""The only way from a request to SQL: every tool calls `prepare_sql`, never the compiler.

GMM-8 and GMM-9 add their request checks before the compile, and GMM-8 its check of the SQL after.
"""

from __future__ import annotations

import datetime as dt

from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.catalog import Catalog
from governed_metrics_mcp.semantic.engine import METRIC_TIME, Dialect


def prepare_sql(request: MetricRequest, catalog: Catalog, dialect: Dialect) -> str:
    """The SQL for a request the policy accepts; raises `Refusal` for any other."""
    if request.end_date < request.start_date:
        raise Refusal(
            "date-order", "end_date is before start_date: send the earlier date as start_date"
        )
    return catalog.compiler.compile_sql(
        [request.metric],
        [f"{METRIC_TIME}__{request.grain}", *request.dimensions],
        dt.datetime.combine(request.start_date, dt.time.min),
        dt.datetime.combine(request.end_date, dt.time(23, 59, 59)),
        dialect,
    )
