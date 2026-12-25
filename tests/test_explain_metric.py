"""GMM-12: the definition, SQL and Gold-only lineage behind a number, without running anything."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import pathlib
import re
import sys

import pytest
from fixtures import query
from fixtures.gold_duckdb import build
from fixtures.published import (
    BUILD_ID,
    PUBLISHED_AT,
    dbt_manifest,
    published_files,
    write_published,
)
from fixtures.scratch_log import scratch_log
from fixtures.trino_standin import write_credentials
from mcp import Client, StdioServerParameters, stdio_client

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.request import MetricFilter, MetricRequest, Operator
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import explain_metric, list_metrics

REFUSED = json.loads((pathlib.Path(__file__).parent / "fixtures/refused_requests.json").read_text())
GOLD = "iceberg_readonly.bioguardia_"
PATROLS = f"{GOLD}operations.mart_bioguardia_patrol_coverage"
OCCUPANCY = f"{GOLD}biodiversity.mart_bioguardia_camera_occupancy"
EFFORT = f"{GOLD}biodiversity.mart_bioguardia_camera_effort"
ZONES = f"{GOLD}shared.dim_bioguardia_zones"
CORE = {"field": "zone__zone_type", "operator": "in", "values": ["core"]}
PROJECT = "open_data_platform"
PATROL_MODEL = f"model.{PROJECT}.mart_bioguardia_patrol_coverage"


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


def never(sql: str):
    raise AssertionError("explain_metric ran a query")


def call(catalog, tool="explain_metric", dialect=Dialect.TRINO, **arguments):
    server = create_server(
        ServerContext(catalog, dialect, never),
        [list_metrics.register, explain_metric.register],
        scratch_log(),
    )

    async def session():
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    return asyncio.run(session())


def explain(catalog, dialect=Dialect.TRINO, **changes) -> dict:
    result = call(catalog, dialect=dialect, **query.ARGUMENTS | changes)
    assert not result.is_error, result.content
    return result.structured_content


def lineage(answer) -> tuple[list[tuple[str, bool]], int]:
    models = answer["lineage"]["models"]
    assert all(m["table"].endswith(f".{m['name']}") for m in models)
    return [(m["table"], m["read_directly"]) for m in models], answer["lineage"]["outside_gold"]


@pytest.mark.parametrize("grain", [Grain.HOUR, Grain.WHOLE_RANGE])
@pytest.mark.parametrize("dialect", list(Dialect))
def test_the_answer_is_the_definition_and_the_sql_of_a_query(catalog, dialect, grain) -> None:
    answer = explain(catalog, dialect, grain=grain, dimensions=["zone__zone_code"], filters=[CORE])

    listed = call(catalog, "list_metrics").structured_content
    [definition] = [m for m in listed["metrics"] if m["name"] == "bioguardia_patrol_minutes"]
    assert answer["build"] == {"id": BUILD_ID, "published_at": PUBLISHED_AT}
    assert answer["definition"] == definition
    request = MetricRequest(
        Metric.PATROL_MINUTES,
        grain,
        dt.date.fromisoformat(query.ARGUMENTS["start_date"]),
        dt.date.fromisoformat(query.ARGUMENTS["end_date"]),
        (Dimension.ZONE_CODE,),
        (MetricFilter(field=Dimension.ZONE_TYPE, operator=Operator.IN, values=("core",)),),
    )
    # MetricFlow numbers its subqueries differently from one call to the next.
    shown, queried = (
        re.sub(r"subq_\d+", "subq", sql)
        for sql in (answer["sql"], prepare_sql(request, catalog, dialect))
    )
    assert shown == queried


@pytest.mark.parametrize("grain", [Grain.HOUR, Grain.WHOLE_RANGE])
def test_the_sql_gives_the_number(catalog, grain) -> None:
    sql = explain(catalog, Dialect.DUCKDB, grain=grain, filters=[CORE])["sql"]
    with build() as conn:
        assert sum(row[-1] for row in conn.execute(sql).fetchall()) == 97.0  # by hand, as in GMM-8


@pytest.mark.parametrize(
    ("changes", "models", "outside"),
    [
        ({}, [(PATROLS, True)], 3),
        # The zone table is in no dependency of the metric; it comes from the SQL's join.
        ({"dimensions": ["zone__zone_code"]}, [(PATROLS, True), (ZONES, True)], 5),
        ({"filters": [CORE]}, [(PATROLS, True), (ZONES, True)], 5),
        (
            {"metric": "bioguardia_naive_occupancy", "grain": "week"},
            [(OCCUPANCY, True), (EFFORT, False)],
            6,
        ),
    ],
    ids=["patrols", "by_zone", "filtered_by_zone", "occupancy"],
)
def test_lineage(catalog, changes, models, outside) -> None:
    assert lineage(explain(catalog, **changes)) == (models, outside)


def test_no_table_outside_gold_is_named(catalog) -> None:
    dbt = dbt_manifest()
    nodes = {**dbt["nodes"], **dbt["sources"]}
    gold = {n["name"] for n in nodes.values() if n["schema"].startswith("bioguardia_")}
    others = {n["name"] for n in nodes.values()} - gold
    assert len(others) > 10  # the control: there are names to leak

    tables = [f"iceberg_readonly.{n['schema']}.{n['alias']}" for n in dbt["nodes"].values()]
    gold_tables = [table for table in tables if table.startswith(GOLD)]
    assert len(gold_tables) == 24
    for table in gold_tables:
        assert {m.name for m in catalog.lineage.behind([table]).models} <= gold
    text = json.dumps([explain(catalog), explain(catalog, dimensions=["zone__zone_code"])])
    assert not [name for name in others if name in text]


def test_planted_parents(tmp_path) -> None:
    """Only a dbt model in `iceberg.bioguardia_*` is named; each other parent counts once."""
    dbt = dbt_manifest()

    def plant(name, schema, kind="model", database="iceberg", parents=()) -> str:
        node_id = f"{kind}.{PROJECT}.{name}"
        dbt["sources" if kind == "source" else "nodes"][node_id] = {
            "resource_type": kind,
            "database": database,
            "schema": schema,
            "name": name,
            "alias": name,
        }
        dbt["parent_map"][node_id] = list(parents)
        return node_id

    hidden = plant("planted_hidden_gold", "bioguardia_shared")
    outside = [
        plant("planted_silver", "silver", parents=[hidden]),
        plant("planted_marketplace", "marketplace_operations"),
        plant("planted_other_catalog", "bioguardia_shared", database="hive"),
        plant("planted_source", "bioguardia_shared", kind="source"),
        plant("planted_seed", "bioguardia_shared", kind="seed"),
        plant("planted_near_name", "x_bioguardia_shared"),
    ]
    # A cycle back to the patrol model, and one parent that both of them read.
    gold = plant("planted_gold", "bioguardia_shared", parents=[PATROL_MODEL, outside[0]])
    dbt["parent_map"][PATROL_MODEL] = [gold, *outside]

    answer = explain(load_catalog(write_published(tmp_path, published_files(dbt=dbt))))

    assert lineage(answer) == ([(PATROLS, True), (f"{GOLD}shared.planted_gold", False)], 6)
    assert json.dumps(answer).count("planted_") == 2  # the name and the table of `planted_gold`


@pytest.mark.parametrize("entry", REFUSED, ids=lambda entry: entry["id"])
def test_a_request_query_metric_refuses_gets_no_sql(catalog, entry) -> None:
    result = call(catalog, **query.ARGUMENTS | entry["changes"])

    assert result.is_error
    assert result.structured_content is None
    for text in entry["text"]:
        assert text in result.content[0].text
    assert "SELECT\n" not in result.content[0].text


def test_a_range_past_the_limit_is_refused(catalog) -> None:
    result = call(catalog, **query.ARGUMENTS | {"end_date": "2026-12-31"})
    assert result.is_error
    assert "the limit at hour grain is 31 days" in result.content[0].text


def test_a_filter_value_is_in_the_answer_and_nowhere_else(tmp_path) -> None:
    """On the real entry point: not on stderr, in the audit log or in any other file."""
    audit_log = tmp_path / "audit.jsonl"
    published = tmp_path / "published"
    published.mkdir()
    write_published(published)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "governed_metrics_mcp"],
        env={
            "GOVERNED_METRICS_MANIFEST_DIR": str(published),
            "GOVERNED_METRICS_AUDIT_LOG": str(audit_log),
            "GOVERNED_METRICS_TRINO_DIR": str(write_credentials(tmp_path / "trino")),
        },
    )
    planted = {"field": "zone__zone_code", "operator": "in", "values": ["Planted O'Value"]}
    refused = planted | {"field": "zone__zone_type"}

    async def session(errlog):
        async with asyncio.timeout(60), Client(stdio_client(params, errlog)) as client:
            return [
                await client.call_tool("explain_metric", query.ARGUMENTS | {"filters": [f]})
                for f in (planted, refused)
            ]

    with (tmp_path / "stderr").open("w") as errlog:
        answered, turned_down = asyncio.run(session(errlog))

    assert not answered.is_error, answered.content
    assert "'Planted O''Value'" in answered.structured_content["sql"]
    assert turned_down.is_error
    stderr = (tmp_path / "stderr").read_text()
    assert "Planted" not in stderr
    logged = [json.loads(line) for line in audit_log.read_text().splitlines()]
    assert [(e["tool"], e["metric"], e["outcome"], e["rule"]) for e in logged] == [
        ("explain_metric", "bioguardia_patrol_minutes", "answered", None),
        ("explain_metric", "bioguardia_patrol_minutes", "refused", "filter-value"),
    ]
    assert not [
        path for path in tmp_path.rglob("*") if path.is_file() and b"Planted" in path.read_bytes()
    ]
