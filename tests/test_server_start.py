"""GMM-7: `python -m governed_metrics_mcp` serves its tools or says why it will not start."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest
from fixtures.published import (
    BUILD_ID,
    PUBLISHED_AT,
    dbt_manifest,
    fixture_manifest,
    published_files,
    write_published,
)
from fixtures.trino_standin import PASSWORD, write_credentials
from mcp import Client, StdioServerParameters, stdio_client

VARIABLE = "GOVERNED_METRICS_MANIFEST_DIR"
AUDIT_VARIABLE = "GOVERNED_METRICS_AUDIT_LOG"
TRINO_VARIABLE = "GOVERNED_METRICS_TRINO_DIR"
TIMEOUT_S = 60


def refused_start(env: dict[str, str]) -> str:
    """The one stderr line of a server that refused to start."""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "governed_metrics_mcp"],
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )
    assert (result.returncode, result.stdout) == (2, ""), result.stderr
    [line] = result.stderr.splitlines()
    assert line.startswith("governed-metrics-mcp: not starting: ")
    return line


def relation_manifest(index: int, **changes) -> dict:
    manifest = fixture_manifest()
    relation = manifest["semantic_models"][index]["node_relation"] | changes
    relation["relation_name"] = ".".join(
        f'"{relation[key]}"' for key in ("database", "schema_name", "alias")
    )
    manifest["semantic_models"][index]["node_relation"] = relation
    return manifest


def spine_manifest() -> dict:
    manifest = fixture_manifest()
    spine = manifest["project_configuration"]["time_spines"][0]["node_relation"]
    spine |= {"schema_name": "gold_shared", "relation_name": '"iceberg"."gold_shared"."spine"'}
    return manifest


def without_metric(name: str) -> dict:
    manifest = fixture_manifest()
    manifest["metrics"] = [m for m in manifest["metrics"] if m["name"] != name]
    return manifest


def export_days_manifest(**changes) -> dict:
    """The semantic model behind the export days, with `changes` made to it."""
    manifest = fixture_manifest()
    [model] = [m for m in manifest["semantic_models"] if m["name"] == "bioguardia_export_days"]
    model |= changes
    return manifest


def without_model(name: str) -> dict:
    dbt = dbt_manifest()
    del dbt["nodes"][f"model.open_data_platform.{name}"]
    return dbt


def without_source(name: str) -> dict:
    dbt = dbt_manifest()
    del dbt["sources"][f"source.open_data_platform.silver.{name}"]
    return dbt


def loaded_days_before(mart: str) -> dict:
    """A build that does not wait for `mart` before it writes the loaded days."""
    dbt = dbt_manifest()
    parents = dbt["parent_map"]["model.open_data_platform.mart_bioguardia_export_days"]
    parents.remove(f"model.open_data_platform.{mart}")
    return dbt


def test_no_configured_folder_is_refused() -> None:
    assert f"set {VARIABLE}" in refused_start({})


@pytest.mark.parametrize("missing", ["run.json", "semantic_manifest.json", "manifest.json"])
def test_a_missing_file_is_refused(tmp_path, missing) -> None:
    write_published(tmp_path)
    (tmp_path / missing).unlink()
    assert f"cannot read {tmp_path / missing}" in refused_start({VARIABLE: str(tmp_path)})


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        (lambda: published_files() | {"run.json": b"{"}, "run.json is not valid"),
        (lambda: published_files(b"{"), "semantic_manifest.json is not a valid"),
        (lambda: published_files(b"[]"), "semantic_manifest.json is not a valid"),
        (lambda: published_files(b"\xff"), "semantic_manifest.json is not a valid"),
        (
            lambda: published_files(fixture_manifest() | {"semantic_models": []}),
            "semantic_manifest.json is not a valid",
        ),
        (
            lambda: published_files() | {"semantic_manifest.json": b"{}"},
            "semantic_manifest.json does not match its sha256",
        ),
        (
            lambda: published_files(relation_manifest(0, schema_name="silver_bioguardia")),
            "is not in iceberg.bioguardia_*",
        ),
        (
            lambda: published_files(relation_manifest(-1, schema_name="gold_shared")),
            "is not in iceberg.bioguardia_*",
        ),
        (
            lambda: published_files(relation_manifest(0, database="hive")),
            "is not in iceberg.bioguardia_*",
        ),
        (lambda: published_files(spine_manifest()), "is not in iceberg.bioguardia_*"),
        (
            lambda: published_files(without_metric("bioguardia_naive_occupancy")),
            "allowlisted metrics not in the manifest: bioguardia_naive_occupancy",
        ),
        (
            lambda: published_files(without_metric("bioguardia_export_days_landed")),
            "bioguardia_export_days_landed is not in the manifest",
        ),
        (
            lambda: published_files(export_days_manifest(primary_entity="drop")),
            "bioguardia_export_days_landed has no export_day__source_id",
        ),
        (lambda: published_files(dbt=b"{"), ": manifest.json is not a valid"),
        (lambda: published_files(dbt=b"[]"), ": manifest.json is not a valid"),
        (lambda: published_files(dbt=b"\xff"), ": manifest.json is not a valid"),
        (lambda: published_files(dbt={"metadata": {}}), ": manifest.json is not a valid"),
        (
            lambda: published_files() | {"manifest.json": b"{}"},
            ": manifest.json does not match its sha256",
        ),
        (
            lambda: published_files(dbt=without_model("bioguardia_time_spine_hour")),
            "no model for iceberg_readonly.bioguardia_shared.bioguardia_time_spine_hour",
        ),
        (
            lambda: published_files(dbt=without_source("bioguardia_ops__patrols")),
            ": manifest.json is not a valid dbt manifest: KeyError",
        ),
        (
            lambda: published_files(dbt=loaded_days_before("mart_bioguardia_patrol_coverage")),
            "can name a day as loaded before it is in"
            " iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage",
        ),
        (
            lambda: published_files(dbt=loaded_days_before("mart_bioguardia_camera_occupancy")),
            "can name a day as loaded before it is in"
            " iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_occupancy",
        ),
        (
            lambda: published_files(dbt=loaded_days_before("dim_bioguardia_zones")),
            "can name a day as loaded before it is in"
            " iceberg_readonly.bioguardia_shared.dim_bioguardia_zones",
        ),
    ],
    ids=[
        "run_not_json",
        "manifest_not_json",
        "manifest_a_list",
        "manifest_not_text",
        "no_semantic_models",
        "two_builds",
        "silver",
        "other_gold",
        "other_catalog",
        "time_spine",
        "metric_not_published",
        "no_export_days",
        "export_days_without_a_source",
        "dbt_not_json",
        "dbt_a_list",
        "dbt_not_text",
        "dbt_empty",
        "dbt_of_another_build",
        "table_without_a_model",
        "parent_without_a_node",
        "loaded_days_before_patrols",
        "loaded_days_before_occupancy",
        "loaded_days_before_zones",
    ],
)
def test_a_bad_manifest_is_refused(tmp_path, files, reason) -> None:
    write_published(tmp_path, files())
    line = refused_start({VARIABLE: str(tmp_path)})
    assert reason in line
    assert "silver_bioguardia" not in line
    assert "gold_shared" not in line
    assert "bioguardia_ops__" not in line


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (None, f"set {AUDIT_VARIABLE} to the absolute path"),
        ("", f"set {AUDIT_VARIABLE} to the absolute path"),
        ("audit.jsonl", "needs an absolute path"),
        ("{folder}", "Is a directory"),
        ("{folder}/run.json/audit.jsonl", "cannot open the audit log"),
        ("/dev/null", "is not a regular file"),
    ],
    ids=["not_set", "empty", "relative", "folder", "under_a_file", "device"],
)
def test_no_audit_log_is_refused(tmp_path, path, reason) -> None:
    write_published(tmp_path)
    env = {VARIABLE: str(tmp_path)}
    if path is not None:
        env[AUDIT_VARIABLE] = path.format(folder=tmp_path)
    assert reason in refused_start(env)


@pytest.mark.parametrize("problem", ["missing", "empty"])
@pytest.mark.parametrize("name", ["password", "trino-cert.pem"])
def test_no_trino_password_or_certificate_is_refused(tmp_path, name, problem) -> None:
    write_published(tmp_path)
    trino_dir = write_credentials(tmp_path / "trino")
    if problem == "empty":
        (trino_dir / name).write_text("\n")
    else:
        (trino_dir / name).unlink()
    env = {
        VARIABLE: str(tmp_path),
        AUDIT_VARIABLE: str(tmp_path / "audit.jsonl"),
        TRINO_VARIABLE: str(trino_dir),
    }
    line = refused_start(env)
    assert str(trino_dir / name) in line
    assert ("is empty" if problem == "empty" else "cannot read") in line
    assert PASSWORD not in line


def test_the_default_trino_folder_is_the_one_odp_writes(tmp_path) -> None:
    write_published(tmp_path)
    env = {
        VARIABLE: str(tmp_path),
        AUDIT_VARIABLE: str(tmp_path / "audit.jsonl"),
        "HOME": str(tmp_path),
    }
    folder = tmp_path / ".config/odp/trino/governed-metrics-mcp"
    assert f"cannot read {folder / 'password'}" in refused_start(env)


def test_list_metrics_returns_only_the_allowlist(tmp_path) -> None:
    write_published(tmp_path)
    audit_log = tmp_path / "audit.jsonl"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "governed_metrics_mcp"],
        env={
            VARIABLE: str(tmp_path),
            AUDIT_VARIABLE: str(audit_log),
            TRINO_VARIABLE: str(write_credentials(tmp_path / "trino")),
        },
    )

    async def session():
        async with asyncio.timeout(TIMEOUT_S), Client(stdio_client(params)) as client:
            return await client.list_tools(), await client.call_tool("list_metrics", {})

    listed, result = asyncio.run(session())

    [line] = audit_log.read_text().splitlines()
    entry = json.loads(line)
    assert (entry["tool"], entry["outcome"], entry["build"]) == (
        "list_metrics",
        "answered",
        BUILD_ID,
    )

    names = [tool.name for tool in listed.tools]
    assert names == ["list_metrics", "query_metric", "explain_metric"]
    assert listed.tools[0].input_schema.get("properties") == {}
    assert not result.is_error, result.content
    # Text comes from the manifest, which ODP may reword; names, dimensions and grains are fixed.
    published = {m["name"]: m for m in fixture_manifest()["metrics"]}
    assert len(published) > 2

    def expected(name, kind, dimensions, grains):
        return {
            "name": name,
            "description": published[name]["description"],
            "type": kind,
            "dimensions": dimensions,
            "grains": grains,
            "grain_note": published[name]["config"]["meta"]["grain"],
        }

    zone = ["zone__zone_code", "zone__zone_type", "zone__reserve_name", "zone__uf"]
    species = ["species__scientific_name", "species__taxon_group"]
    # An alert gets these from the incident it opened.
    incident = ["incident__severity", "incident__incident_type"]
    alert = [*zone, "alert__sensor", *incident]
    detection = [*zone, *species, "species_activity__method"]
    notice = ["enforcement_outcome__infraction_type"]
    month = ["month", "quarter", "year", "whole_range"]
    week, day = ["week", *month], ["day", "week", *month]
    hour = ["hour", *day]
    answer = json.loads(json.dumps(result.structured_content))
    assert answer == {
        "build": {"id": BUILD_ID, "published_at": PUBLISHED_AT},
        "metrics": [
            expected(f"bioguardia_{name}", kind, dimensions, grains)
            for name, kind, dimensions, grains in [
                ("patrol_minutes", "simple", zone, hour),
                ("patrolled_zone_hours", "simple", zone, hour),
                ("deforestation_alerts", "simple", alert, day),
                ("confirmed_deforestation_alerts", "simple", alert, day),
                ("mean_days_to_validation", "simple", alert, day),
                ("incidents", "simple", zone + incident, day),
                ("resolved_incidents", "simple", zone + incident, day),
                ("mean_hours_to_resolution", "simple", zone + incident, day),
                ("infraction_notices", "simple", notice, month),
                ("fines_brl", "simple", notice, month),
                ("seedling_survival_30d", "ratio", zone + species, month),
                ("seedling_survival_90d", "ratio", zone + species, month),
                ("seedling_survival_365d", "ratio", zone + species, month),
                ("agb_carbon_stock_mg", "simple", zone, month),
                ("total_carbon_stock_mg", "simple", zone, month),
                ("naive_occupancy", "ratio", zone + species, week),
                ("species_richness", "simple", detection, week),
                ("acoustic_detections", "simple", detection, week),
                ("camera_trap_detections", "simple", detection, week),
                ("camera_images", "simple", zone, week),
                ("blank_image_rate", "ratio", zone, week),
            ]
        ],
    }
