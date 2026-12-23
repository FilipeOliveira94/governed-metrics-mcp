"""Runs the real tools on stdio over the DuckDB fixture, as a subprocess of the stdio test."""

from __future__ import annotations

from fixtures.gold_duckdb import build
from fixtures.query import duckdb_context, fixture_catalog
from fixtures.scratch_log import scratch_log
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.tools import TOOLS


def main() -> None:
    create_server(duckdb_context(fixture_catalog(), build()), TOOLS, scratch_log()).run("stdio")


if __name__ == "__main__":
    main()
