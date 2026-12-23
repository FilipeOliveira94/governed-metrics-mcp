"""GMM-5 P2 and P6: MetricFlow writes the SQL with no connection, no dbt and public names only."""

from __future__ import annotations

import ast
import json
import pathlib
import re
import subprocess
import sys

import pytest
from fixtures.gold_duckdb import build
from fixtures.proof import END, MANIFEST_PATH, PROOF_QUERIES, START
from metricflow.protocols.sql_client import SqlEngine
from metricflow.sql.render.trino import TrinoSqlPlanRenderer
from metricflow_semantics.errors.error_classes import InvalidManifestException

from governed_metrics_mcp.semantic import engine
from governed_metrics_mcp.semantic import manifest as manifest_module
from governed_metrics_mcp.semantic.engine import Dialect, MetricCompiler
from governed_metrics_mcp.semantic.manifest import ManifestError, load_manifest, sub_daily_metrics

ADAPTER_FILES = [pathlib.Path(module.__file__) for module in (engine, manifest_module)]
# A relation in a catalog: "iceberg"."x" or iceberg.x, but not iceberg_readonly.
SOURCE_CATALOG_REF = re.compile(r'(?<![\w"])"?iceberg"?\.')


@pytest.fixture(scope="module")
def compiler() -> MetricCompiler:
    return MetricCompiler(MANIFEST_PATH.read_text())


@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize("query", PROOF_QUERIES, ids=lambda q: q.key)
def test_explain_writes_sql_on_the_read_only_catalog(compiler, query, dialect) -> None:
    sql = compiler.compile_sql(query.metrics, query.group_by, START, END, dialect)

    assert sql.lstrip().startswith(("--", "SELECT"))
    relations = re.findall(r"\b(?:FROM|JOIN)\s+([\w.\"]+)", sql)
    assert relations, sql
    assert all(r.startswith("iceberg_readonly.bioguardia_") for r in relations), relations
    assert not SOURCE_CATALOG_REF.search(sql)
    assert re.search(r"BETWEEN (timestamp )?'2026-11-\d\d", sql)  # the time range reached it


def test_compile_needs_no_dbt_and_no_connection() -> None:
    code = (
        "import sys, pathlib\n"
        "from governed_metrics_mcp.semantic.engine import MetricCompiler, Dialect\n"
        "from fixtures.proof import MANIFEST_PATH, PROOF_QUERIES, START, END\n"
        "c = MetricCompiler(MANIFEST_PATH.read_text())\n"
        "for q in PROOF_QUERIES:\n"
        "    for d in Dialect:\n"
        "        c.compile_sql(q.metrics, q.group_by, START, END, d)\n"
        "loaded = sorted(m for m in sys.modules if m == 'dbt' or m.startswith('dbt.'))\n"
        "net = sorted(m for m in ('duckdb', 'trino') if m in sys.modules)\n"
        "print(loaded, net)\n"
    )
    tests_dir = str(pathlib.Path(__file__).parent)
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONPATH": tests_dir, "PATH": ""},
    )
    assert out.stdout.strip() == "[] []"


def test_time_range_is_required_and_ordered(compiler) -> None:
    q = PROOF_QUERIES[0]
    with pytest.raises(ValueError, match="end is before start"):
        compiler.compile_sql(q.metrics, q.group_by, END, START, Dialect.TRINO)
    with pytest.raises(TypeError):
        compiler.compile_sql(q.metrics, q.group_by, dialect=Dialect.TRINO)  # type: ignore[call-arg]


@pytest.mark.parametrize("group_by", [(), ("zone__reserve_name",), ("metric_time__day",)])
def test_an_hour_grain_metric_keeps_its_last_day_without_an_hour_group_by(
    compiler, group_by
) -> None:
    """MetricFlow's own range ends at the last midnight there. Z3 has 7 minutes at 05:00 that day,
    and Z1 has 200 at the midnight after it."""
    sql = compiler.compile_sql(["bioguardia_patrol_minutes"], group_by, START, END, Dialect.DUCKDB)
    with build() as conn:
        assert sum(row[-1] for row in conn.execute(sql).fetchall()) == 117.5


def test_measure_without_a_time_dimension_is_refused_at_load() -> None:
    """MetricFlow refuses it, and the adapter's own grain check treats it as hourly."""
    manifest = json.loads(MANIFEST_PATH.read_text())
    model = next(
        m for m in manifest["semantic_models"] if m["name"] == "bioguardia_camera_occupancy"
    )
    assert "bioguardia_naive_occupancy" not in sub_daily_metrics(
        load_manifest(json.dumps(manifest))
    )
    model["defaults"] = None
    assert "bioguardia_naive_occupancy" in sub_daily_metrics(load_manifest(json.dumps(manifest)))
    with pytest.raises(InvalidManifestException, match="aggregation time dimension"):
        MetricCompiler(json.dumps(manifest))


def test_legacy_time_spine_configuration_is_refused() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text())
    manifest["project_configuration"]["time_spine_table_configurations"] = [
        {"location": "silver.spine", "column_name": "ds", "grain": "day"}
    ]
    with pytest.raises(ManifestError, match="legacy time spine"):
        MetricCompiler(json.dumps(manifest))


def test_day_grain_metrics_need_no_hour_group_by(compiler) -> None:
    sql = compiler.compile_sql(
        ["bioguardia_naive_occupancy"], ["zone__reserve_name"], START, END, Dialect.TRINO
    )
    assert "dim_bioguardia_zones" in sql


def test_client_refuses_to_run_sql() -> None:
    client = engine.NoConnectionClient(SqlEngine.TRINO, TrinoSqlPlanRenderer())
    for call in (client.query, client.execute, client.dry_run):
        with pytest.raises(RuntimeError, match="no warehouse connection"):
            call("SELECT 1")


@pytest.mark.parametrize(
    ("field", "value"),
    [("database", "hive"), ("schema_name", "silver_bioguardia"), ("schema_name", "gold_olist")],
)
def test_manifest_outside_bioguardia_gold_is_refused(field, value) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text())
    relation = manifest["semantic_models"][0]["node_relation"]
    relation[field] = value
    relation.pop("relation_name")
    with pytest.raises(ManifestError, match="is not in iceberg.bioguardia_"):
        MetricCompiler(json.dumps(manifest))


def test_time_spine_outside_bioguardia_gold_is_refused() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text())
    spine = manifest["project_configuration"]["time_spines"][0]["node_relation"]
    spine["schema_name"] = "gold_shared"
    spine.pop("relation_name")
    with pytest.raises(ManifestError):
        MetricCompiler(json.dumps(manifest))


def test_the_row_limit_reaches_the_sql(compiler) -> None:
    q = PROOF_QUERIES[0]
    sql = compiler.compile_sql(q.metrics, q.group_by, START, END, Dialect.TRINO, limit=7)
    assert sql.rstrip().endswith("LIMIT 7")


@pytest.mark.parametrize("adapter_file", ADAPTER_FILES, ids=lambda path: path.stem)
def test_adapter_uses_public_metricflow_names_only(adapter_file) -> None:
    source = adapter_file.read_text()
    tree = ast.parse(source)
    assert len(source.splitlines()) <= 150

    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported += [f"{node.module}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
    metricflow_names = [n for n in imported if n.startswith("metricflow")]
    assert metricflow_names
    for name in metricflow_names:
        assert not any(part.startswith("_") for part in name.split(".")), name

    # No monkeypatching: no setattr, and no assignment to an attribute of an imported name.
    imported_roots = {n.rsplit(".", 1)[-1] for n in metricflow_names}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"setattr", "delattr"}
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    assert target.value.id not in imported_roots, ast.unparse(target)
