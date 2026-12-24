"""A `query_metric` call that the DuckDB fixture answers, and the server that answers it."""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
from collections.abc import Sequence

import duckdb
from mcp import Client

from fixtures.gold_duckdb import TODAY
from fixtures.published import published_files, write_published
from fixtures.scratch_log import scratch_log
from governed_metrics_mcp.policy.limits import LIMITS, Limits
from governed_metrics_mcp.semantic.catalog import Catalog, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import RunSql, ServerContext
from governed_metrics_mcp.server.tools import TOOLS
from governed_metrics_mcp.server.warehouse import duckdb_runner

NAME = "query_metric"
# The DuckDB fixture's proof period. The refused requests change these.
ARGUMENTS = {
    "metric": "bioguardia_patrol_minutes",
    "grain": "hour",
    "start_date": "2026-11-30",
    "end_date": "2026-12-13",
}
EXPORT_DAYS_TABLE = "mart_bioguardia_export_days"


def fixture_catalog(dbt: dict | None = None) -> Catalog:
    """The fixture build's catalog; `dbt` replaces its `manifest.json`."""
    with tempfile.TemporaryDirectory() as directory:
        return load_catalog(write_published(pathlib.Path(directory), published_files(dbt=dbt)))


def duckdb_context(
    catalog: Catalog, conn: duckdb.DuckDBPyConnection, limits: Limits = LIMITS
) -> ServerContext:
    return ServerContext(catalog, Dialect.DUCKDB, duckdb_runner(conn, limits), lambda: TODAY)


def metric_only(run: RunSql) -> RunSql:
    """`run` for the metric's own query; the server's checks before and after find nothing."""

    def fake(sql: str) -> Sequence[tuple]:
        return run(sql) if "metric_time" in sql and EXPORT_DAYS_TABLE not in sql else []

    return fake


def call(context: ServerContext, tool: str = NAME, **changes):
    """What an MCP client gets from the real tools; `changes` are made to ARGUMENTS."""
    server = create_server(context, TOOLS, scratch_log())

    async def session():
        async with Client(server) as client:
            return await client.call_tool(tool, ARGUMENTS | changes)

    return asyncio.run(session())


def answers(context: ServerContext, requests: Sequence[dict]) -> list[dict]:
    """The answers to many requests from one server, which saves starting it for each."""
    server = create_server(context, TOOLS, scratch_log())

    async def session():
        async with Client(server) as client:
            return [await client.call_tool(NAME, request) for request in requests]

    results = asyncio.run(session())
    for request, result in zip(requests, results, strict=True):
        assert not result.is_error, (request, result.content)
    return [result.structured_content for result in results]


def answer(context: ServerContext, **changes) -> dict:
    result = call(context, **changes)
    assert not result.is_error, result.content
    return result.structured_content


def total(answered: dict) -> float:
    """The sum of the metric over all rows of an answer."""
    column = answered["columns"].index(answered["metric"])
    return sum(row[column] or 0 for row in answered["rows"])


def by_group(answered: dict) -> dict:
    """The value of each group, for an answer with one dimension and no period."""
    value = answered["columns"].index(answered["metric"])
    return {row[1 - value]: row[value] for row in answered["rows"]}
