"""Runs the audited server on stdio with a tool that fails on demand, for `test_audit_log.py`."""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import resource
import tempfile
import time
import warnings
from enum import StrEnum

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from fixtures import request_tool
from fixtures.gold_duckdb import build
from fixtures.published import write_published
from governed_metrics_mcp.policy.audit import AuditLog
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.registration import add_tool
from governed_metrics_mcp.server.warehouse import duckdb_runner

LOG_VARIABLE = "TEST_AUDIT_LOG"
SECRET_VARIABLE = "TEST_PLANTED_SECRET"  # noqa: S105
# The most bytes the server may write to a file, to make the audit log fail like a full disk.
FILE_SIZE_VARIABLE = "TEST_FILE_SIZE"


class Mode(StrEnum):
    CRASH = "crash"
    METRICFLOW = "metricflow"
    WARN = "warn"
    TOOL_ERROR = "tool-error"
    UNKNOWN_RULE = "unknown-rule"
    SLOW = "slow"


def register_fail(server: MCPServer, context: ServerContext) -> None:
    def fail(mode: Mode, day: dt.date) -> str:
        secret = os.environ[SECRET_VARIABLE]
        match mode:
            case Mode.CRASH:
                try:
                    raise ValueError(f"cause {secret}")
                except ValueError as exc:
                    raise RuntimeError(f"SELECT '{day}' {secret}") from exc
            case Mode.METRICFLOW:
                midnight = dt.datetime.combine(day, dt.time.min)
                return context.catalog.compiler.compile_sql(
                    ["bioguardia_patrol_minutes"],
                    ["metric_time__hour"],
                    midnight,
                    midnight,
                    context.dialect,
                )
            case Mode.WARN:
                warnings.warn(f"{day} {secret}", stacklevel=1)
                return "warned"
            case Mode.TOOL_ERROR:
                raise ToolError(f"{day} {secret}")
            case Mode.UNKNOWN_RULE:
                raise Refusal(secret, f"{day}")
            case Mode.SLOW:
                time.sleep(1)
                return "slept"

    add_tool(server, fail)


def main() -> None:
    conn = build()
    with tempfile.TemporaryDirectory() as directory:
        catalog = load_catalog(write_published(pathlib.Path(directory)))
    context = ServerContext(catalog, Dialect.DUCKDB, duckdb_runner(conn))
    audit_log = AuditLog(pathlib.Path(os.environ[LOG_VARIABLE]))
    if size := os.environ.get(FILE_SIZE_VARIABLE):
        resource.setrlimit(resource.RLIMIT_FSIZE, (int(size), resource.RLIM_INFINITY))
    create_server(context, [request_tool.register, register_fail], audit_log).run("stdio")


if __name__ == "__main__":
    main()
