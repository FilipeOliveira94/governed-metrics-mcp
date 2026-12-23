"""GMM-8: what the policy refuses before any SQL is written, and what a filter becomes."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import pathlib
import re

import pytest
from fixtures import query
from fixtures.gold_duckdb import build
from fixtures.published import fixture_manifest, published_files, write_published
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from governed_metrics_mcp.policy.allowlist import (
    FILTER_VALUES,
    WHOLE_NUMBERS,
    Dimension,
    Grain,
    Metric,
)
from governed_metrics_mcp.policy.audit import AuditLog
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import (
    MAX_FILTERS,
    MAX_VALUES,
    MetricFilter,
    MetricRequest,
    Operator,
)
from governed_metrics_mcp.policy.validation import where_filter
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import FIRST_DATE, LAST_DATE, Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.tools import TOOLS

START, END = dt.date(2026, 11, 30), dt.date(2026, 12, 13)
REFUSED = json.loads((pathlib.Path(__file__).parent / "fixtures/refused_requests.json").read_text())

# Patrol minutes in the proof period, by hand from `fixtures/gold_duckdb.py`: Z1 30 and Z3 60 + 7
# are core, Z2 15.5 is buffer, and 5 are in a zone with no row in the zone table.
ALL, CORE, BUFFER, UNKNOWN = 117.5, 97.0, 15.5, 5.0


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


@pytest.fixture(scope="module")
def conn():
    connection = build()
    yield connection
    connection.close()


@pytest.fixture
def server(catalog, conn, tmp_path):
    audit_log = AuditLog(tmp_path / "audit.jsonl")
    return create_server(query.duckdb_context(catalog, conn), TOOLS, audit_log)


@pytest.fixture
def compiled(catalog, monkeypatch) -> list:
    """The calls that reached the compiler."""
    calls = []
    compile_sql = catalog.compiler.compile_sql

    def spy(*args, **kwargs):
        calls.append(args)
        return compile_sql(*args, **kwargs)

    monkeypatch.setattr(catalog.compiler, "compile_sql", spy)
    return calls


def call(server, **changes):
    async def session():
        async with Client(server) as client:
            return await client.call_tool(query.NAME, query.ARGUMENTS | changes)

    return asyncio.run(session())


def patrol_total(server, *filters) -> float:
    result = call(server, filters=list(filters))
    assert not result.is_error, result.content
    return query.total(result.structured_content)


def by_type(operator, *values):
    return {"field": "zone__zone_type", "operator": operator, "values": list(values)}


def by_code(operator, *values):
    return {"field": "zone__zone_code", "operator": operator, "values": list(values)}


@pytest.mark.parametrize("entry", REFUSED, ids=lambda entry: entry["id"])
def test_the_refused_requests(server, compiled, entry, tmp_path) -> None:
    result = call(server, **entry["changes"])

    assert result.is_error
    for text in entry["text"]:
        assert text in result.content[0].text
    assert compiled == []
    [line] = map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines())
    rule = "invalid-arguments" if entry["rule"] == "schema" else entry["rule"]
    assert (line["tool"], line["outcome"], line["rule"]) == (query.NAME, "refused", rule)

    # The rule is not in the text; the audit log reads it from the exception (GMM-10).
    with pytest.raises(ToolError) as error:
        asyncio.run(server.call_tool(query.NAME, query.ARGUMENTS | entry["changes"]))
    cause = error.value.__cause__
    if entry["rule"] == "schema":
        assert isinstance(cause, ValidationError)
    else:
        assert isinstance(cause, Refusal)
        assert cause.rule == entry["rule"]


def test_the_unchanged_request_is_answered(server, compiled) -> None:
    """The control of the refused set: only the changes make those requests wrong."""
    assert patrol_total(server) == ALL
    assert len(compiled) == 2  # the metric and the export days


def unchecked(**changes) -> MetricRequest:
    """A request that did not go through a tool's schema."""
    values = {
        "metric": "bioguardia_patrol_minutes",
        "grain": "hour",
        "start_date": START,
        "end_date": END,
    }
    return MetricRequest(**values | changes)


def unchecked_filter(**changes) -> MetricFilter:
    values = {"field": "zone__zone_code", "operator": "in", "values": ("Z1",)} | changes
    return MetricFilter.model_construct(**values)


@pytest.mark.parametrize(
    ("request_", "rule", "allowed"),
    [
        (unchecked(metric="secret_metric"), "metric", list(Metric)),
        (unchecked(grain="secret_grain"), "grain", ["hour", "day"]),
        (unchecked(dimensions=("secret__name",)), "dimension", ["zone__zone_code"]),
        (
            unchecked(filters=(unchecked_filter(field="secret__name"),)),
            "filter-field",
            ["zone__zone_code"],
        ),
        (
            unchecked(filters=(unchecked_filter(operator="secret"),)),
            "filter-operator",
            ["in", "not_in"],
        ),
        (unchecked(filters=(unchecked_filter(values=("secret=1",)),)), "filter-value", []),
        (unchecked(filters=(unchecked_filter(values=("Z1\n",)),)), "filter-value", []),
        (unchecked(filters=(unchecked_filter(values=(1,)),)), "filter-value", []),
        (unchecked(filters=(unchecked_filter(values=()),)), "filter-value", ["1 to 20"]),
        (
            unchecked(filters=(unchecked_filter(values=("Z1",) * (MAX_VALUES + 1)),)),
            "filter-value",
            ["1 to 20"],
        ),
        (unchecked(filters=(unchecked_filter(),) * (MAX_FILTERS + 1)), "filter-count", ["5"]),
    ],
    ids=[
        "metric",
        "grain",
        "dimension",
        "filter_field",
        "filter_operator",
        "filter_value",
        "line_break",
        "not_text",
        "no_values",
        "too_many_values",
        "too_many_filters",
    ],
)
def test_the_policy_does_not_rely_on_the_schema(catalog, compiled, request_, rule, allowed) -> None:
    with pytest.raises(Refusal) as refusal:
        prepare_sql(request_, catalog, Dialect.TRINO)
    assert refusal.value.rule == rule
    assert all(name in str(refusal.value) for name in allowed)
    assert "secret" not in str(refusal.value)  # a refusal never repeats what was sent
    assert compiled == []


def test_filters_on_duckdb(server) -> None:
    assert patrol_total(server, by_type("in", "core")) == CORE
    assert patrol_total(server, by_type("in", "core", "buffer")) == CORE + BUFFER
    assert patrol_total(server, by_type("in", "core"), by_code("not_in", "Z1")) == 67.0
    assert patrol_total(server, by_code("in", "Z1", "Z1")) == 30.0


@pytest.mark.parametrize(
    ("operator", "expected"),
    # Camera days detected / active per week, then summed over the two weeks.
    [("in", 3 / 14 + 7 / 7), ("not_in", 3 / 14 + 1 / 7)],
)
def test_a_species_filter_on_a_ratio(server, operator, expected) -> None:
    """The filter applies to both sides of the ratio, before it is divided."""
    result = call(
        server,
        metric="bioguardia_naive_occupancy",
        grain="week",
        filters=[{"field": "species__taxon_group", "operator": operator, "values": ["bird"]}],
    )
    assert not result.is_error, result.content
    assert query.total(result.structured_content) == pytest.approx(expected, abs=1e-9)


def test_not_in_counts_rows_whose_value_is_unknown(server) -> None:
    """Filipe's decision: a plain NOT IN would drop them, and give 15.5."""
    outside = patrol_total(server, by_type("not_in", "core"))
    assert outside == BUFFER + UNKNOWN
    assert outside + patrol_total(server, by_type("in", "core")) == ALL


@pytest.mark.parametrize("value", ["Z1' OR zone_id IS NOT NULL --", "Z1') OR ('a' IN ('a", "''"])
def test_sql_in_an_accepted_value_is_compared_as_text(server, value) -> None:
    assert patrol_total(server, by_code("in", value)) == 0
    assert patrol_total(server, by_code("not_in", value)) == ALL


@pytest.mark.parametrize("dialect", list(Dialect))
def test_a_filter_value_is_quoted_without_the_pattern_in_front(dialect) -> None:
    """`where_filter` is safe alone: it quotes, and refuses what MetricFlow would render."""
    item = unchecked_filter(values=("a' OR 1=1 --", "Onça"))
    assert where_filter(item, dialect) == (
        "({{ Dimension('zone__zone_code') }} IN ('a'' OR 1=1 --', 'Onça'))"
    )
    for value in ("{{ 7*7 }}", "{% raw %}", "{# x #}", "}"):
        with pytest.raises(Refusal) as refusal:
            where_filter(unchecked_filter(values=(value,)), dialect)
        assert refusal.value.rule == "filter-value"


@pytest.mark.parametrize("dimension", list(Dimension))
def test_every_dimension_has_a_value_rule_and_can_be_filtered(catalog, dimension) -> None:
    listed = FILTER_VALUES[dimension]  # a KeyError here: a new dimension has no rule
    value = listed[0] if listed else "Área de Proteção Ambiental Mata do Sabiá-Cinza 2"
    info = next(info for info in catalog.metrics.values() if dimension in info.dimensions)
    request = MetricRequest(
        info.name,
        info.grains[0],
        START,
        END,
        filters=(MetricFilter(field=dimension, operator=Operator.IN, values=(value,)),),
    )
    literal = value if dimension in WHOLE_NUMBERS else f"'{value}'"
    assert f" IN ({literal})" in prepare_sql(request, catalog, Dialect.TRINO)


def test_a_whole_number_is_never_quoted_text_nor_sql() -> None:
    """`where_filter` alone: a severity that is not a number cannot reach the SQL."""
    severity = Dimension.INCIDENT_SEVERITY
    item = unchecked_filter(field=severity, values=("1", "5"))
    assert where_filter(item, Dialect.TRINO) == "({{ Dimension('incident__severity') }} IN (1, 5))"
    with pytest.raises(ValueError, match="invalid literal"):
        where_filter(unchecked_filter(field=severity, values=("1) OR (1=1",)), Dialect.TRINO)


def test_a_filter_in_the_metric_definition_is_kept(tmp_path, conn) -> None:
    """As in ODP-190: the metric filters on a dimension the server does not serve."""
    manifest = fixture_manifest()
    patrols = next(
        m for m in manifest["semantic_models"] if m["name"] == "bioguardia_patrol_coverage"
    )
    zones = next(m for m in manifest["semantic_models"] if m["name"] == "bioguardia_zones")
    patrols["dimensions"].append(
        zones["dimensions"][0] | {"name": "is_long", "expr": "patrol_minutes > 20"}
    )
    metric = next(m for m in manifest["metrics"] if m["name"] == Metric.PATROL_MINUTES)
    own = "{{ Dimension('patrol_coverage__is_long') }}"
    metric["filter"] = {"where_filters": [{"where_sql_template": own}]}
    catalog = load_catalog(write_published(tmp_path, published_files(manifest)))

    def total(*filters) -> float:
        request = MetricRequest(Metric.PATROL_MINUTES, Grain.HOUR, START, END, filters=filters)
        return sum(
            r[-1] for r in conn.execute(prepare_sql(request, catalog, Dialect.DUCKDB)).fetchall()
        )

    assert total() == 90.0  # Z1 30 and Z3 60; its other row has 7
    only_z3 = MetricFilter(field=Dimension.ZONE_CODE, operator=Operator.IN, values=("Z3",))
    assert total(only_z3) == 60.0


@pytest.mark.parametrize("metric", list(Metric))
def test_the_accepted_dates_work_at_every_grain(catalog, metric) -> None:
    for grain in catalog.metrics[metric].grains:
        for day in (FIRST_DATE, LAST_DATE):
            sql = prepare_sql(MetricRequest(metric, grain, day, day), catalog, Dialect.TRINO)
            assert f"'{day.year}-" in sql
        # The first day opens a week, month, quarter and year, so no period is cut.
        first = MetricRequest(metric, grain, FIRST_DATE, FIRST_DATE)
        opening = rf"(BETWEEN|>=) timestamp '{FIRST_DATE}"
        assert re.search(opening, prepare_sql(first, catalog, Dialect.TRINO))
