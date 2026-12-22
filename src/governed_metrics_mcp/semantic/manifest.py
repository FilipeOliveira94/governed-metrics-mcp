"""Parse ODP's semantic manifest and keep it inside BioGuardia Gold.

Relations move from catalog `iceberg` to `iceberg_readonly`, the one the Trino user can read.
"""

from __future__ import annotations

# First on purpose: importing `implementations.node_relation` before it is a circular import.
import metricflow_semantic_interfaces.protocols  # noqa: F401
from metricflow_semantic_interfaces.implementations.node_relation import PydanticNodeRelation
from metricflow_semantic_interfaces.implementations.semantic_manifest import (
    PydanticSemanticManifest,
)
from metricflow_semantic_interfaces.type_enums.time_granularity import TimeGranularity
from metricflow_semantics.model.dbt_manifest_parser import (
    parse_manifest_from_dbt_generated_manifest,
)

SOURCE_CATALOG = "iceberg"
READ_CATALOG = "iceberg_readonly"
GOLD_SCHEMA_PREFIX = "bioguardia_"


class ManifestError(ValueError):
    """The published manifest is missing, invalid or outside BioGuardia Gold."""


def _read_relation(relation: PydanticNodeRelation, owner: str) -> PydanticNodeRelation:
    gold = f"{SOURCE_CATALOG}.{GOLD_SCHEMA_PREFIX}"
    if not f"{relation.database}.{relation.schema_name}".startswith(gold):
        # The relation is not named: MCP clients keep the server's stderr (rule 2).
        raise ManifestError(f"the relation of {owner} is not in {gold}*")
    return PydanticNodeRelation(
        alias=relation.alias, schema_name=relation.schema_name, database=READ_CATALOG
    )


def sub_daily_metrics(manifest: PydanticSemanticManifest) -> frozenset[str]:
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
        model.node_relation = _read_relation(model.node_relation, f"semantic model {model.name}")
    for spine in manifest.project_configuration.time_spines:
        spine.node_relation = _read_relation(spine.node_relation, "a time spine")
    return manifest
