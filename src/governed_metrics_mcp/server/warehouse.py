"""The only way from a request to rows: every tool calls `run_request`, never `run_sql`.

Trino gives the read-only user no way to set its own limits (ODP-141), so the runners here time
each query, count what it reads, and stop it.
"""

from __future__ import annotations

import contextlib
import logging
import pathlib
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

import duckdb
import trino

from governed_metrics_mcp.policy.limits import LIMITS, Limit, LimitHit, Limits, limit_refusal
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.manifest import READ_CATALOG
from governed_metrics_mcp.server.context import RunSql, ServerContext

TRINO_USER = "governed-metrics-mcp"
# Per HTTP request: Trino answers a poll within about a second, also while the query runs.
_REQUEST_TIMEOUT_SECONDS = 10

_log = logging.getLogger(__name__)


def run_request(
    context: ServerContext, request: MetricRequest, limits: Limits = LIMITS
) -> Sequence[tuple]:
    """The rows for a request inside every limit; raises `Refusal` for any other."""
    if context.run_sql is None:
        raise RuntimeError("this server has no warehouse connection")
    sql = prepare_sql(request, context.catalog, context.dialect, limits)
    info = context.catalog.metrics[request.metric]
    try:
        rows = context.run_sql(sql)
    except LimitHit as hit:
        raise limit_refusal(hit.limit, request, info, hit.limits) from None
    # The SQL asks for one row more than the limit. A cut answer would read as a complete one.
    if len(rows) > limits.max_rows:
        raise limit_refusal(Limit.ROWS, request, info, limits)
    return rows


def duckdb_runner(conn: duckdb.DuckDBPyConnection, limits: Limits = LIMITS) -> RunSql:
    """Runs SQL on DuckDB, interrupted at the time limit."""

    def run(sql: str) -> Sequence[tuple]:
        # A cursor per call: the SDK runs sync tools in worker threads.
        cursor = conn.cursor()
        done = threading.Event()

        def watch() -> None:
            if done.wait(limits.timeout_seconds):
                return
            # Again and again: DuckDB forgets an interrupt that arrives between two statements.
            while not done.wait(0.05):
                cursor.interrupt()

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            return cursor.execute(sql).fetchall()
        except duckdb.InterruptException:
            raise LimitHit(Limit.TIMEOUT, limits) from None
        finally:
            done.set()
            watcher.join()
            cursor.close()

    return run


def trino_runner(connect: Callable[[], trino.dbapi.Connection], limits: Limits = LIMITS) -> RunSql:
    """Runs SQL on Trino, cancelled at the time limit or the scan limit.

    The client reports the query's progress at every poll, about once a second, and once more at
    the end, so a query that read too much is refused even when it finished before a poll.
    """

    def run(sql: str) -> Sequence[tuple]:
        started = time.monotonic()

        def check(stats: dict[str, Any]) -> None:
            # No default: without this number there would be no scan limit.
            if stats["physicalInputBytes"] > limits.max_scan_bytes:
                raise LimitHit(Limit.SCAN, limits)
            if time.monotonic() - started > limits.timeout_seconds:
                raise LimitHit(Limit.TIMEOUT, limits)

        with contextlib.closing(connect()) as conn:
            cursor = conn.cursor(stats_callback=check)
            try:
                cursor.execute(sql)
                return [tuple(row) for row in cursor.fetchall()]
            except BaseException:
                try:
                    cursor.cancel()
                except Exception:
                    # Trino drops a query that no client polls, after 5 minutes by default.
                    _log.warning("a stopped query could not be cancelled on Trino")
                raise

    return run


def connect_readonly(
    secrets_dir: pathlib.Path, host: str = "localhost", port: int = 8443
) -> trino.dbapi.Connection:
    """A connection as ODP's read-only user, with the password and certificate in `secrets_dir`."""
    password = (secrets_dir / "password").read_text().strip()
    return trino.dbapi.connect(
        host=host,
        port=port,
        user=TRINO_USER,
        source=TRINO_USER,
        http_scheme="https",
        auth=trino.auth.BasicAuthentication(TRINO_USER, password),
        verify=str(secrets_dir / "trino-cert.pem"),
        catalog=READ_CATALOG,
        # One attempt: a retry would add to the time limit, and could start the query twice.
        request_timeout=_REQUEST_TIMEOUT_SECONDS,
        max_attempts=1,
    )
