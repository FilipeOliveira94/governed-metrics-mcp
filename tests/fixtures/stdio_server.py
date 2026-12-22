"""Runs the MCP server on stdio over the DuckDB fixture, as a subprocess of the stdio test."""

from __future__ import annotations

from fixtures.gold_duckdb import build
from fixtures.proof import MANIFEST_PATH
from governed_metrics_mcp.semantic.engine import Dialect, MetricCompiler
from governed_metrics_mcp.server.app import create_server


def main() -> None:
    conn = build()
    compiler = MetricCompiler(MANIFEST_PATH.read_text())
    # A cursor per call: the SDK runs sync tools in worker threads.
    server = create_server(
        compiler, lambda sql: conn.cursor().execute(sql).fetchall(), Dialect.DUCKDB
    )
    server.run("stdio")


if __name__ == "__main__":
    main()
