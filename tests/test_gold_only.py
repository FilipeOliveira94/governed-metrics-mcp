"""GMM-8: generated SQL reads BioGuardia Gold only (rule 2), and no person column loads (rule 3)."""

from __future__ import annotations

import datetime as dt

import pytest
from fixtures.proof import END, MANIFEST_PATH, START
from fixtures.published import fixture_manifest, published_files, write_published

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.relations import check_relations
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect, MetricCompiler
from governed_metrics_mcp.semantic.manifest import ManifestError

GOLD = "iceberg_readonly.bioguardia_shared.dim_zones"
TRINO, DUCKDB = Dialect.TRINO, Dialect.DUCKDB


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT * FROM {GOLD}",
        f'SELECT * FROM "iceberg_readonly"."bioguardia_shared"."dim_zones" z JOIN {GOLD} USING (a)',
        f"SELECT * FROM (SELECT 1 AS a FROM {GOLD}) t WHERE a IN (SELECT a FROM {GOLD})",
        f"WITH a AS (SELECT * FROM {GOLD}), b AS (SELECT * FROM a) SELECT * FROM b",
        f"SELECT 'FROM iceberg.silver.x' FROM {GOLD} -- FROM iceberg.silver.x",
    ],
    ids=["plain", "join", "subqueries", "cte", "names_in_text"],
)
@pytest.mark.parametrize("dialect", list(Dialect))
def test_bioguardia_gold_passes(sql, dialect) -> None:
    check_relations(sql, dialect)


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        (TRINO, "SELECT * FROM iceberg_readonly.bronze.staff"),
        (TRINO, "SELECT * FROM iceberg_readonly.silver.staff"),
        (TRINO, "SELECT * FROM iceberg_readonly.gold_shared.dim_date"),
        (TRINO, "SELECT * FROM iceberg_readonly.marketplace_operations.orders"),
        (TRINO, "SELECT * FROM iceberg_readonly.information_schema.tables"),
        (TRINO, "SELECT * FROM iceberg.bioguardia_shared.dim_zones"),
        (TRINO, "SELECT * FROM hive.bioguardia_shared.dim_zones"),
        (TRINO, "SELECT * FROM iceberg_readonly.x_bioguardia_shared.dim_zones"),
        (TRINO, 'SELECT * FROM iceberg_readonly."bioguardia_shared.x".dim_zones'),
        (TRINO, "SELECT * FROM bioguardia_shared.dim_zones"),
        (TRINO, "SELECT * FROM dim_zones"),
        (TRINO, 'SELECT * FROM iceberg_readonly.bioguardia_shared."dim_zones$files"'),
        (TRINO, f'SELECT * FROM "x".{GOLD}'),
        (TRINO, f"SELECT * FROM {GOLD}, iceberg.silver.staff"),
        (TRINO, f"SELECT * FROM {GOLD} LEFT JOIN iceberg.silver.staff USING (a)"),
        (TRINO, f"SELECT * FROM {GOLD} WHERE a IN (SELECT a FROM iceberg.silver.staff)"),
        (TRINO, f"SELECT * FROM {GOLD} WHERE a IN (TABLE iceberg.silver.staff)"),
        (DUCKDB, f"SELECT * FROM {GOLD} WHERE a IN (FROM iceberg.silver.staff)"),
        (TRINO, f"SELECT * FROM {GOLD} --\r WHERE a IN (SELECT a FROM iceberg.silver.staff)"),
        (TRINO, f"SELECT (SELECT max(cpf) FROM iceberg.silver.staff) FROM {GOLD}"),
        (TRINO, f"SELECT 1 FROM {GOLD} UNION SELECT cpf FROM iceberg.silver.staff"),
        (TRINO, "WITH a AS (SELECT * FROM iceberg.silver.staff) SELECT * FROM a"),
        (TRINO, "WITH a AS (SELECT * FROM a) SELECT * FROM a"),
        # A CTE's name does not excuse the same name where the CTE is not visible.
        (TRINO, f"WITH b AS (SELECT * FROM a), a AS (SELECT * FROM {GOLD}) SELECT * FROM b"),
        (TRINO, f"SELECT * FROM {GOLD} WHERE x IN (WITH a AS (SELECT 1) SELECT * FROM a)"),
        (TRINO, f"SELECT * FROM a JOIN (WITH a AS (SELECT * FROM {GOLD}) SELECT * FROM a) b"),
        (TRINO, f"WITH RECURSIVE a AS (SELECT * FROM {GOLD}) SELECT * FROM a"),
        (DUCKDB, f"WITH b AS (SELECT * FROM a), a AS (SELECT * FROM {GOLD}) SELECT * FROM b"),
        (TRINO, "SELECT * FROM TABLE(iceberg_readonly.system.query(query => 'SELECT 1'))"),
        (TRINO, f"SELECT * FROM {GOLD} CROSS JOIN UNNEST(ARRAY[1]) AS t (a)"),
        (TRINO, f"SELECT 1 FROM {GOLD}; SELECT 1 FROM {GOLD}"),
        (TRINO, f"DROP TABLE {GOLD}"),
        (TRINO, "SHOW TABLES FROM iceberg.silver"),
        (TRINO, f"EXPLAIN SELECT * FROM {GOLD}"),
        (TRINO, "SELECT FROM WHERE ("),
        (TRINO, ""),
        (DUCKDB, "SELECT * FROM read_parquet('s3://odp-evaluation/x.parquet')"),
        (DUCKDB, "SELECT * FROM 's3://odp-evaluation/x.parquet'"),
    ],
)
def test_anything_else_is_refused(dialect, sql) -> None:
    with pytest.raises(Refusal) as refusal:
        check_relations(sql, dialect)
    assert refusal.value.rule == "gold-only"
    for name in ("silver", "bronze", "gold_shared", "odp-evaluation", "staff"):
        assert name not in str(refusal.value)


@pytest.mark.parametrize("dialect", list(Dialect))
def test_every_published_metric_passes(dialect) -> None:
    """With all its dimensions, which is when MetricFlow writes CTEs: GMM-13 can pick any."""
    compiler = MetricCompiler(MANIFEST_PATH.read_text())
    with_cte = 0
    for metric in compiler.manifest.metrics:
        name = metric.name
        group_by = [f"metric_time__{compiler.grains(name)[0]}", *sorted(compiler.dimensions(name))]
        sql = compiler.compile_sql([name], group_by, START, END, dialect)
        check_relations(sql, dialect)
        with_cte += "WITH " in sql
    assert with_cte


def find(items: list[dict], name: str) -> dict:
    return next(item for item in items if item["name"] == name)


def zone_dimensions(manifest: dict) -> list[dict]:
    return find(manifest["semantic_models"], "bioguardia_zones")["dimensions"]


def load(tmp_path, manifest: dict):
    return load_catalog(write_published(tmp_path, published_files(manifest)))


def test_silver_in_a_metric_filter_never_leaves_prepare_sql(tmp_path) -> None:
    """The check at load sees the models' tables only, not a table inside an expression."""
    manifest = fixture_manifest()
    planted = "{{ Dimension('zone__zone_type') }} IN (SELECT zone_type FROM iceberg.silver.zones)"
    find(manifest["metrics"], Metric.PATROL_MINUTES)["filter"] = {
        "where_filters": [{"where_sql_template": planted}]
    }
    catalog = load(tmp_path, manifest)
    request = MetricRequest(
        Metric.PATROL_MINUTES, Grain.HOUR, dt.date(2026, 11, 30), dt.date(2026, 12, 13)
    )
    with pytest.raises(Refusal) as refusal:
        prepare_sql(request, catalog, TRINO)
    assert refusal.value.rule == "gold-only"


@pytest.mark.parametrize(
    "expr",
    ["zone_type", "upper(zone_code)", "(SELECT max(code) FROM iceberg.silver.zones)"],
)
def test_an_allowlisted_dimension_with_another_column_stops_the_load(tmp_path, expr) -> None:
    manifest = fixture_manifest()
    find(zone_dimensions(manifest), "zone_code")["expr"] = expr
    with pytest.raises(ManifestError, match=f"{Dimension.ZONE_CODE} is not the column") as error:
        load(tmp_path, manifest)
    assert "silver" not in str(error.value)


@pytest.mark.parametrize(
    ("name", "expr"),
    [
        ("full_name", None),
        ("ranger_name", None),
        ("reported_by_citizen_id", None),
        ("offender_document", None),
        ("EMAIL", None),
        ("centroid_lat", None),
        ("reporter_longitude", None),
        ("home_municipality_code", None),
        ("notes", None),
        ("comments", None),
        ("ranger_id", None),
        ("observer_name", None),
        ("ranger_full_name", None),
        ("surname", None),
        ("location", None),
        ("home_location", None),
        ("gps_point", None),
        ("track_geom", None),
        ("responsible", "coalesce(leader_staff_id, 'none')"),
    ],
)
def test_a_person_location_or_free_text_dimension_stops_the_load(tmp_path, name, expr) -> None:
    manifest = fixture_manifest()
    dimensions = zone_dimensions(manifest)
    dimensions.append(dimensions[0] | {"name": name, "expr": expr})
    with pytest.raises(ManifestError, match="a person, a location or free text"):
        load(tmp_path, manifest)


def test_a_person_entity_stops_the_load(tmp_path) -> None:
    """MetricFlow can group by an entity's name, so it counts as a dimension."""
    manifest = fixture_manifest()
    patrols = find(manifest["semantic_models"], "bioguardia_patrol_coverage")
    zone = find(patrols["entities"], "zone")
    patrols["entities"].append(zone | {"name": "leader", "expr": "leader_staff_id"})
    with pytest.raises(ManifestError, match="a person, a location or free text"):
        load(tmp_path, manifest)


def test_other_new_dimensions_load(tmp_path) -> None:
    """Names close to the list, and an expression like the ones ODP-190 adds."""
    manifest = fixture_manifest()
    dimensions = zone_dimensions(manifest)
    for name, expr in [
        ("reserve_municipality_name", None),
        ("offender_type", None),
        ("total_measured", "total_carbon_stock_mg is not null"),
    ]:
        dimensions.append(dimensions[0] | {"name": name, "expr": expr})
    assert set(load(tmp_path, manifest).metrics) == set(Metric)
