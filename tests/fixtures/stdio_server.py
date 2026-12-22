"""Runs `query_metric` on stdio over the DuckDB fixture, as a subprocess of the stdio test."""

from __future__ import annotations

import pathlib
import tempfile

from fixtures.gold_duckdb import build
from fixtures.published import write_published
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.tools import query_metric


def main() -> None:
    conn = build()
    with tempfile.TemporaryDirectory() as directory:
        catalog = load_catalog(write_published(pathlib.Path(directory)))
    # A cursor per call: the SDK runs sync tools in worker threads.
    context = ServerContext(
        catalog, Dialect.DUCKDB, lambda sql: conn.cursor().execute(sql).fetchall()
    )
    create_server(context, [query_metric.register]).run("stdio")


if __name__ == "__main__":
    main()
