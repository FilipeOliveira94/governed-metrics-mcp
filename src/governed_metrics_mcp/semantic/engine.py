"""Compile metric requests to SQL with MetricFlow, with no warehouse connection.

MetricFlow parses ODP's `semantic_manifest.json` and writes the SQL; this module never runs it.
Relations move from catalog `iceberg` to `iceberg_readonly`, the one the Trino user can read.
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
from metricflow_semantic_interfaces.implementations.node_relation import PydanticNodeRelation
from metricflow_semantic_interfaces.implementations.semantic_manifest import (
    PydanticSemanticManifest,
)
from metricflow_semantic_interfaces.type_enums.time_granularity import TimeGranularity
from metricflow_semantics.model.dbt_manifest_parser import (
    parse_manifest_from_dbt_generated_manifest,
)
from metricflow_semantics.model.semantic_manifest_lookup import SemanticManifestLookup

SOURCE_CATALOG = "iceberg"
READ_CATALOG = "iceberg_readonly"
GOLD_SCHEMA_PREFIX = "bioguardia_"
HOUR_GROUP_BY = "metric_time__hour"


class Dialect(StrEnum):
    DUCKDB = "duckdb"
    TRINO = "trino"


_RENDERERS: dict[Dialect, tuple[SqlEngine, type[SqlPlanRenderer]]] = {
    Dialect.DUCKDB: (SqlEngine.DUCKDB, DuckDbSqlPlanRenderer),
    Dialect.TRINO: (SqlEngine.TRINO, TrinoSqlPlanRenderer),
}


class ManifestError(ValueError):
    """The semantic manifest names a relation outside BioGuardia Gold."""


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


def _read_relation(relation: PydanticNodeRelation) -> PydanticNodeRelation:
    gold = f"{SOURCE_CATALOG}.{GOLD_SCHEMA_PREFIX}"
    if not f"{relation.database}.{relation.schema_name}".startswith(gold):
        raise ManifestError(f"relation {relation.relation_name} is not in {gold}*")
    return PydanticNodeRelation(
        alias=relation.alias, schema_name=relation.schema_name, database=READ_CATALOG
    )


def _sub_daily_metrics(manifest: PydanticSemanticManifest) -> frozenset[str]:
    """Metrics whose time dimension is finer than a day (the patrol hour grain)."""
    fine: set[str] = set()
    for model in manifest.semantic_models:
        grains = {d.name: d.type_params.time_granularity for d in model.dimensions if d.type_params}
        default = model.defaults.agg_time_dimension if model.defaults else None
        for measure in model.measures:
            grain = grains.get(measure.agg_time_dimension or default or "")
            if grain is None or grain.to_int() < TimeGranularity.DAY.to_int():  # fail closed
                fine.add(measure.name)
    return frozenset(
        m.name
        for m in manifest.metrics
        if any(i.name in fine for i in m.type_params.input_measures)
    )


def load_manifest(manifest_json: str) -> PydanticSemanticManifest:
    """Parse a dbt semantic manifest and point every relation at the read-only catalog."""
    manifest = parse_manifest_from_dbt_generated_manifest(manifest_json)
    if manifest.project_configuration.time_spine_table_configurations:
        raise ManifestError("legacy time spine configurations are not supported")
    for model in manifest.semantic_models:
        model.node_relation = _read_relation(model.node_relation)
    for spine in manifest.project_configuration.time_spines:
        spine.node_relation = _read_relation(spine.node_relation)
    return manifest


class MetricCompiler:
    """Writes one SQL statement per request, for DuckDB or Trino."""

    def __init__(self, manifest_json: str) -> None:
        manifest = load_manifest(manifest_json)
        self._lookup = SemanticManifestLookup(manifest)
        self._sub_daily = _sub_daily_metrics(manifest)
        self._engines: dict[Dialect, MetricFlowEngine] = {}

    def _engine(self, dialect: Dialect) -> MetricFlowEngine:
        if dialect not in self._engines:
            sql_engine, renderer = _RENDERERS[dialect]
            client = NoConnectionClient(sql_engine, renderer())
            self._engines[dialect] = MetricFlowEngine(self._lookup, client)
        return self._engines[dialect]

    def compile_sql(
        self,
        metrics: Sequence[str],
        group_by: Sequence[str],
        start: dt.datetime,
        end: dt.datetime,
        dialect: Dialect,
    ) -> str:
        """SQL for the metrics by the group-by items, inside [start, end]."""
        if end < start:
            raise ValueError("end is before start")
        # MetricFlow 0.213/0.214 cuts the range end to midnight unless the query groups by
        # metric_time__hour, yet compares hour values: the last day's later hours drop out.
        hourly = self._sub_daily.intersection(metrics)
        if hourly and HOUR_GROUP_BY not in group_by:
            raise ValueError(
                f"{', '.join(sorted(hourly))} has an hour grain: group by {HOUR_GROUP_BY}"
            )
        request = MetricFlowQueryRequest.create(
            metric_names=list(metrics),
            group_by_names=list(group_by),
            time_constraint_start=start,
            time_constraint_end=end,
            order_by_names=list(group_by),
        )
        return self._engine(dialect).explain(request).sql_statement.sql
