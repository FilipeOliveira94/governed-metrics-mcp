"""GMM-30: nothing is served by zone code when ODP's build does not check that a code is one zone.

At scale 1, Gold built before ODP-200 has codes that stand for two zones.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fixtures import query
from fixtures.gold_duckdb import build
from fixtures.published import dbt_manifest
from fixtures.query import ARGUMENTS, answer, call, duckdb_context, fixture_catalog, total
from mcp import Client

from governed_metrics_mcp.policy.allowlist import Dimension, Metric
from governed_metrics_mcp.policy.audit import AuditLog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import TOOLS

CODE = "zone__zone_code"
ATTRIBUTES = ["zone__zone_type", "zone__reserve_name", "zone__uf"]
CHECK = "test.open_data_platform.unique_dim_bioguardia_zones_zone_code.5f538083d7"
BY_CODE = {
    "grouped": {"dimensions": [CODE]},
    "grouped_with_the_reserve": {"dimensions": ["zone__reserve_name", CODE]},
    "in": {"filters": [{"field": CODE, "operator": "in", "values": ["Z1"]}]},
    "not_in": {"filters": [{"field": CODE, "operator": "not_in", "values": ["Z1"]}]},
}
DAYS = {"grain": "day"}


def without_the_check() -> dict:
    manifest = dbt_manifest()
    del manifest["nodes"][CHECK]
    return manifest


def changed_check(**changes) -> dict:
    """The manifest with the zone code's test changed; a dict changes some of a part's keys."""
    manifest = dbt_manifest()
    node = manifest["nodes"][CHECK]
    for name, value in changes.items():
        node[name] = node[name] | value if isinstance(value, dict) else value
    return manifest


def never(sql: str):
    raise AssertionError("a query ran")


@pytest.fixture(scope="module")
def unchecked():
    return fixture_catalog(without_the_check())


@pytest.fixture(scope="module")
def merged():
    """Gold where zones Z1 and Z2 have the code Z1."""
    with build() as conn:
        conn.execute(
            "UPDATE iceberg_readonly.bioguardia_shared.dim_bioguardia_zones"
            " SET zone_code = 'Z1' WHERE zone_id = 'Z2'"
        )
        yield conn


def refusal(context: ServerContext, tool: str = query.NAME, **changes) -> str:
    result = call(context, tool, **changes)
    assert result.is_error
    [content] = result.content
    return content.text


def assert_says_why(text: str) -> None:
    assert "does not check that a zone code stands for only one zone" in text
    assert "newer platform build" in text


@pytest.mark.parametrize("changes", BY_CODE.values(), ids=BY_CODE)
def test_two_zones_are_never_merged_under_one_code(merged, unchecked, changes) -> None:
    """A manifest that wrongly claims the check gives wrong rows, so the refusal is what stops
    them."""
    with build() as conn:
        right = answer(duckdb_context(fixture_catalog(), conn), **DAYS, **changes)
    wrong = answer(duckdb_context(fixture_catalog(), merged), **DAYS, **changes)
    assert right["rows"] != wrong["rows"]
    assert_says_why(refusal(duckdb_context(unchecked, merged), **DAYS, **changes))


@pytest.mark.parametrize("tool", ["query_metric", "explain_metric"])
@pytest.mark.parametrize("changes", BY_CODE.values(), ids=BY_CODE)
def test_no_query_is_written_or_run(unchecked, tool, changes) -> None:
    context = ServerContext(unchecked, Dialect.DUCKDB, never)
    assert_says_why(refusal(context, tool, **changes))


def test_every_metric_with_a_zone_is_refused(unchecked) -> None:
    context = ServerContext(unchecked, Dialect.DUCKDB, never)
    zoned = [info for info in unchecked.metrics.values() if CODE in info.dimensions]
    assert len(zoned) == len(Metric) - 2  # notices and fines have no zone
    for info in zoned:
        for changes in BY_CODE.values():
            assert_says_why(refusal(context, metric=info.name, grain="month", **changes))


def test_what_the_refusal_suggests_is_answered(unchecked) -> None:
    with build() as conn:
        context = duckdb_context(unchecked, conn)
        text = refusal(context, dimensions=[CODE, "zone__uf"])
        assert all(name in text for name in ATTRIBUTES)
        everything = total(answer(context))
        assert total(answer(context, dimensions=["zone__uf"])) == everything
        for name in ATTRIBUTES:
            assert total(answer(context, dimensions=[name])) == everything
        core = {"field": "zone__zone_type", "operator": "in", "values": ["core"]}
        assert 0 < total(answer(context, filters=[core])) < everything


def test_every_metric_with_the_code_has_what_the_refusal_suggests(unchecked) -> None:
    for info in unchecked.metrics.values():
        if CODE in info.dimensions:
            assert set(ATTRIBUTES) <= set(info.dimensions)


@pytest.mark.parametrize(
    "manifest",
    [
        without_the_check(),
        changed_check(config={"severity": "warn"}),
        changed_check(config={"where": "zone_type = 'core'"}),
        changed_check(config={"error_if": "> 1000"}),
        changed_check(config={"fail_calc": "0"}),
        changed_check(config={"limit": 0}),
        changed_check(config={"severity": None}),
        changed_check(column_name="zone_id"),
        changed_check(attached_node="model.open_data_platform.dim_bioguardia_species"),
        changed_check(attached_node=None),
        changed_check(test_metadata={"name": "not_null"}),
        changed_check(test_metadata={"namespace": "another_package"}),
        changed_check(test_metadata=None),
        changed_check(resource_type="analysis"),
    ],
    ids=[
        "no_test",
        "warns_only",
        "some_zones_only",
        "fails_late",
        "counts_nothing",
        "reads_no_row",
        "no_severity",
        "on_the_zone_id",
        "on_another_table",
        "on_no_table",
        "another_test",
        "another_package",
        "not_generic",
        "not_a_test",
    ],
)
def test_only_a_whole_check_of_the_code_counts(manifest) -> None:
    assert fixture_catalog(manifest).unchecked_names == {Dimension.ZONE_CODE}


@pytest.mark.parametrize("severity", ["ERROR", "error"])
def test_the_check_odp_publishes_counts(severity) -> None:
    catalog = fixture_catalog(changed_check(config={"severity": severity}))
    assert catalog.unchecked_names == frozenset()


def test_a_second_weaker_test_does_not_hide_the_check() -> None:
    manifest = dbt_manifest()
    weaker = changed_check(config={"severity": "warn"})["nodes"][CHECK]
    manifest["nodes"] |= {f"{CHECK}0": weaker}
    assert fixture_catalog(manifest).unchecked_names == frozenset()


def test_the_audit_log_has_the_rule_and_not_the_value(unchecked, tmp_path) -> None:
    context = ServerContext(unchecked, Dialect.DUCKDB, never)
    path = tmp_path / "audit.jsonl"
    server = create_server(context, TOOLS, AuditLog(path))
    typed = {"field": CODE, "operator": "in", "values": ["Typed Value"]}

    async def session():
        async with Client(server) as client:
            return await client.call_tool(query.NAME, ARGUMENTS | {"filters": [typed]})

    assert asyncio.run(session()).is_error
    [line] = path.read_text().splitlines()
    entry = json.loads(line)
    assert (entry["outcome"], entry["rule"]) == ("refused", "ambiguous-zone")
    assert "Typed" not in line
