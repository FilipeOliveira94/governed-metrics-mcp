"""GMM-7: the catalog serves allowlisted names only, and lists what a query accepts."""

from __future__ import annotations

import copy
import datetime as dt

import pytest
from fixtures.gold_duckdb import build
from fixtures.published import BUILD_ID, fixture_manifest, published_files, write_published

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.semantic.manifest import ManifestError

START, END = dt.date(2026, 11, 30), dt.date(2026, 12, 13)


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


def test_the_build_is_kept_for_answers_and_the_audit_log(catalog) -> None:
    assert catalog.build.id == BUILD_ID
    assert catalog.build.published_at == dt.datetime(2026, 12, 22, 10, 15, 0, 123456, tzinfo=dt.UTC)


def test_a_dimension_added_by_odp_is_not_served(tmp_path) -> None:
    manifest = fixture_manifest()
    zones = next(m for m in manifest["semantic_models"] if m["name"] == "bioguardia_zones")
    planted = copy.deepcopy(next(d for d in zones["dimensions"] if d["name"] == "zone_code"))
    planted["name"] = planted["expr"] = "biome"
    zones["dimensions"].append(planted)

    catalog = load_catalog(write_published(tmp_path, published_files(manifest)))

    zoned = {
        m: info for m, info in catalog.metrics.items() if Dimension.ZONE_CODE in info.dimensions
    }
    assert len(zoned) == len(Metric) - 2  # notices and fines have no zone
    for metric, info in zoned.items():
        assert "zone__biome" in catalog.compiler.dimensions(metric)  # the plant took
        assert "zone__biome" not in info.dimensions


@pytest.mark.parametrize("metric", list(Metric))
def test_listed_grains_are_the_ones_that_run(catalog, metric) -> None:
    """Each listed grain runs on the DuckDB Gold fixture; each other grain is refused, rightly:
    the compiler does not accept it either."""
    listed = catalog.metrics[metric].grains
    assert listed
    conn = build()
    start, end = (dt.datetime.combine(day, dt.time()) for day in (START, END))
    for grain in Grain:
        request = MetricRequest(metric, grain, START, END)
        if grain in listed:
            assert conn.execute(prepare_sql(request, catalog, Dialect.DUCKDB)).fetchall()
        else:
            with pytest.raises(Refusal, match="not available at this grain"):
                prepare_sql(request, catalog, Dialect.DUCKDB)
            with pytest.raises(Exception, match="hour grain|metric_time"):
                catalog.compiler.compile_sql(
                    [metric], [f"metric_time__{grain}"], start, end, Dialect.DUCKDB
                )
    conn.close()


@pytest.mark.parametrize("metric", list(Metric))
def test_listed_dimensions_compile(catalog, metric) -> None:
    info = catalog.metrics[metric]
    request = MetricRequest(metric, info.grains[0], START, END, info.dimensions)
    sql = prepare_sql(request, catalog, Dialect.TRINO)
    assert all(dimension in sql for dimension in info.dimensions)


def test_reversed_dates_are_refused_with_a_rule(catalog) -> None:
    with pytest.raises(Refusal, match="end_date is before start_date") as refusal:
        prepare_sql(
            MetricRequest(Metric.PATROL_MINUTES, Grain.HOUR, END, START), catalog, Dialect.TRINO
        )
    assert refusal.value.rule == "date-order"


def test_an_allowlisted_dimension_must_be_published(tmp_path) -> None:
    manifest = fixture_manifest()
    zones = next(m for m in manifest["semantic_models"] if m["name"] == "bioguardia_zones")
    zones["dimensions"] = [d for d in zones["dimensions"] if d["name"] != "zone_type"]
    with pytest.raises(
        ManifestError, match=f"dimensions not in the manifest: {Dimension.ZONE_TYPE}"
    ):
        load_catalog(write_published(tmp_path, published_files(manifest)))


@pytest.mark.parametrize(
    "changes",
    [
        {"run_prefix": "runs/../latest/"},
        {"run_prefix": "runs/20261222T101500Z__a;b/"},
        {"run_prefix": None},
        {"published_at": "2026-12-22T10:15:00"},
        {"published_at": "yesterday"},
        {"files": {}},
        {"files": []},
    ],
    ids=["dots", "shell", "null_prefix", "no_offset", "not_a_time", "no_hash", "files_a_list"],
)
def test_a_bad_run_file_is_refused(tmp_path, changes) -> None:
    with pytest.raises(ManifestError, match="run.json"):
        load_catalog(write_published(tmp_path, published_files(**changes)))
