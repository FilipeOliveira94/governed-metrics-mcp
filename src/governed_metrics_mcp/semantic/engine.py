"""Compile metric requests to SQL with MetricFlow, with no warehouse connection.

MetricFlow reads the parsed manifest and writes the SQL; this module never runs it.
Only public MetricFlow names are imported (GMM-5, P6).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from metricflow.engine.metricflow_engine import MetricFlowEngine, MetricFlowQueryRequest
from metricflow.protocols.sql_client import SqlEngine
from metricflow.sql.render.duckdb_renderer import DuckDbSqlPlanRenderer
from metricflow.sql.render.sql_plan_renderer import SqlPlanRenderer
from metricflow.sql.render.trino import TrinoSqlPlanRenderer
from metricflow_semantic_interfaces.type_enums.dimension_type import DimensionType
from metricflow_semantic_interfaces.type_enums.time_granularity import TimeGranularity
from metricflow_semantics.model.semantic_manifest_lookup import SemanticManifestLookup

from governed_metrics_mcp.semantic.manifest import load_manifest, sub_daily_metrics

METRIC_TIME = "metric_time"
HOUR_GROUP_BY = f"{METRIC_TIME}__hour"
# MetricFlow fails after LAST_DATE and silently moves a start before 2000 to 2000-01-01, which cuts
# that week. FIRST_DATE opens a week, a month, a quarter and a year.
FIRST_DATE = dt.date(2001, 1, 1)
LAST_DATE = dt.date(2040, 12, 30)


class Dialect(StrEnum):
    DUCKDB = "duckdb"
    TRINO = "trino"


_RENDERERS: dict[Dialect, tuple[SqlEngine, type[SqlPlanRenderer]]] = {
    Dialect.DUCKDB: (SqlEngine.DUCKDB, DuckDbSqlPlanRenderer),
    Dialect.TRINO: (SqlEngine.TRINO, TrinoSqlPlanRenderer),
}


@dataclass(frozen=True)
class NoConnectionClient:
    """A MetricFlow `SqlClient` that renders SQL and refuses to run anything."""

    sql_engine_type: SqlEngine
    sql_plan_renderer: SqlPlanRenderer

    def query(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError("the compiler has no warehouse connection")

    execute = dry_run = query

    def close(self) -> None:
        return None

    def render_bind_parameter_key(self, bind_parameter_key: str) -> str:
        return bind_parameter_key


class MetricCompiler:
    """Writes one SQL statement per request, for DuckDB or Trino."""

    def __init__(self, manifest_json: str) -> None:
        self.manifest = load_manifest(manifest_json)
        self._lookup = SemanticManifestLookup(self.manifest)
        self._sub_daily = sub_daily_metrics(self.manifest)
        self._engines: dict[Dialect, MetricFlowEngine] = {}

    def _engine(self, dialect: Dialect) -> MetricFlowEngine:
        if dialect not in self._engines:
            sql_engine, renderer = _RENDERERS[dialect]
            client = NoConnectionClient(sql_engine, renderer())
            self._engines[dialect] = MetricFlowEngine(self._lookup, client)
        return self._engines[dialect]

    def dimensions(self, metric: str) -> frozenset[str]:
        """The metric's categorical dimensions, by group-by name; time is asked for by grain."""
        found = self._engine(Dialect.TRINO).simple_dimensions_for_metrics([metric])
        return frozenset(d.dunder_name for d in found if d.type is DimensionType.CATEGORICAL)

    def grains(self, metric: str) -> tuple[str, ...]:
        """The time grains `compile_sql` accepts for the metric, finest first."""
        found = self._engine(Dialect.TRINO).simple_dimensions_for_metrics([metric])
        [finest] = {d.type_params.time_granularity for d in found if d.name == METRIC_TIME}
        coarser = [g for g in TimeGranularity if g.to_int() >= finest.to_int()]
        return tuple(g.value for g in sorted(coarser, key=lambda g: g.to_int()))

    def compile_sql(
        self,
        metrics: Sequence[str],
        group_by: Sequence[str],
        start: dt.datetime,
        end: dt.datetime,
        dialect: Dialect,
        limit: int | None = None,
        where: Sequence[str] = (),
    ) -> str:
        """SQL for the metrics by the group-by items, inside [start, end].

        The columns come in MetricFlow's order, not in the order of `group_by`. `where` holds
        filters from `policy/`, never text from a client. MetricFlow widens the range to whole
        periods, except for a metric with an hour grain by a coarser one: there it is exact.
        """
        if end < start:
            raise ValueError("end is before start")
        # MetricFlow 0.213/0.214 cuts the range end to midnight unless the query groups by
        # metric_time__hour, yet compares hour values: the last day's later hours drop out. So the
        # range of such a query is a filter on the hour, not MetricFlow's own constraint.
        exact = bool(self._sub_daily.intersection(metrics)) and HOUR_GROUP_BY not in group_by
        if exact:
            hour = f"{{{{ TimeDimension('{METRIC_TIME}', 'hour') }}}}"
            in_range = f"({hour} >= timestamp '{start}' AND {hour} <= timestamp '{end}')"
            where = [in_range, *where]
        request = MetricFlowQueryRequest.create(
            metric_names=list(metrics),
            group_by_names=list(group_by),
            limit=limit,
            where_constraints=list(where) or None,
            time_constraint_start=None if exact else start,
            time_constraint_end=None if exact else end,
            order_by_names=list(group_by),
        )
        return self._engine(dialect).explain(request).sql_statement.sql

    def compile_values_sql(self, dimension: str, where: str, dialect: Dialect, limit: int) -> str:
        """SQL for the distinct values of one dimension that `where` keeps, with no metric.

        It reads the dimension's own table, which has no date, so there is no time range.
        """
        request = MetricFlowQueryRequest.create(
            group_by_names=[dimension], where_constraints=[where], limit=limit
        )
        return self._engine(dialect).explain(request).sql_statement.sql
