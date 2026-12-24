"""The only way from a request to SQL: every tool calls `prepare_sql`, never the compiler.

The server's own checks behind an answer, which export days are loaded and which filter values
exist, get their SQL here too.
"""

from __future__ import annotations

import datetime as dt

from governed_metrics_mcp.policy.allowlist import FILTER_VALUES, Grain
from governed_metrics_mcp.policy.freshness import covered_days
from governed_metrics_mcp.policy.limits import LIMITS, Limits, check_range
from governed_metrics_mcp.policy.relations import check_relations
from governed_metrics_mcp.policy.request import MetricFilter, MetricRequest, Operator
from governed_metrics_mcp.policy.validation import validate, where_filter
from governed_metrics_mcp.semantic.catalog import (
    EXPORT_DAYS_METRIC,
    EXPORT_SOURCE_DIMENSION,
    Catalog,
)
from governed_metrics_mcp.semantic.engine import FIRST_DATE, LAST_DATE, METRIC_TIME, Dialect

# Every BioGuardia mart behind a metric is built from this export alone; a test checks it for the
# allowlisted metrics.
EXPORT_SOURCE = "bioguardia_ops"
_END_OF_DAY = dt.time(23, 59, 59)


def prepare_sql(
    request: MetricRequest, catalog: Catalog, dialect: Dialect, limits: Limits = LIMITS
) -> str:
    """The SQL for a request the policy accepts; raises `Refusal` for any other.

    It asks for one row more than the row limit, so `run_request` can tell a full answer from a
    cut one.
    """
    validate(request, catalog)
    info = catalog.metrics[request.metric]
    check_range(request, info, limits)
    first, last = request.start_date, request.end_date
    if info.grains[0] is Grain.HOUR:
        # MetricFlow widens a range to whole periods, but not for these (`compile_sql`).
        covers = covered_days(request, Grain.HOUR)
        first, last = covers.first, covers.last
    whole = request.grain is Grain.WHOLE_RANGE
    period = () if whole else (f"{METRIC_TIME}__{request.grain}",)
    sql = catalog.compiler.compile_sql(
        [request.metric],
        [*period, *request.dimensions],
        dt.datetime.combine(first, dt.time.min),
        dt.datetime.combine(last, _END_OF_DAY),
        dialect,
        limit=limits.max_rows + 1,
        where=[where_filter(item, dialect) for item in request.filters],
    )
    check_relations(sql, dialect)
    return sql


def prepare_export_days(catalog: Catalog, dialect: Dialect, limits: Limits = LIMITS) -> str:
    """The SQL for each export day and whether it is loaded (1 or 0). Nothing in it is a client's.

    The metric is not in the allowlist, so this does not go through `validate`. The range is every
    date a request may have, because the newest loaded day can be outside the one asked for.
    """
    sql = catalog.compiler.compile_sql(
        [EXPORT_DAYS_METRIC],
        [f"{METRIC_TIME}__day"],
        dt.datetime.combine(FIRST_DATE, dt.time.min),
        dt.datetime.combine(LAST_DATE, _END_OF_DAY),
        dialect,
        limit=limits.max_rows + 1,
        where=[f"({{{{ Dimension('{EXPORT_SOURCE_DIMENSION}') }}}} = '{EXPORT_SOURCE}')"],
    )
    check_relations(sql, dialect)
    return sql


def prepare_known_values(
    request: MetricRequest, catalog: Catalog, dialect: Dialect, limits: Limits = LIMITS
) -> list[tuple[MetricFilter, str]]:
    """For each filter on a field without a closed list, the SQL for which of its values exist.

    The zone and species tables have no date, so this SQL has no time range: the one exception to
    rule 4, decided by Filipe. It looks up the values of one filter, at most `MAX_VALUES`.
    """
    validate(request, catalog)
    prepared = []
    for item in request.filters:
        if FILTER_VALUES[item.field] is not None:
            continue
        wanted = item.model_copy(update={"operator": Operator.IN})
        sql = catalog.compiler.compile_values_sql(
            item.field, where_filter(wanted, dialect), dialect, limits.max_rows + 1
        )
        check_relations(sql, dialect)
        prepared.append((item, sql))
    return prepared
