"""The only way from a request to rows: every tool calls `run_request`, never `run_sql`.

Trino gives the read-only user no way to set its own limits (ODP-141), so the runners here time
each query, count what it reads, and stop it.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import pathlib
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import duckdb
import trino

from governed_metrics_mcp.policy.allowlist import Dimension
from governed_metrics_mcp.policy.limits import (
    LIMITS,
    Limit,
    LimitHit,
    Limits,
    check_refusal,
    limit_refusal,
)
from governed_metrics_mcp.policy.prepare import (
    prepare_export_days,
    prepare_known_values,
    prepare_sql,
)
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.relations import output_columns
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.manifest import READ_CATALOG
from governed_metrics_mcp.server.context import RunSql, ServerContext

TRINO_USER = "governed-metrics-mcp"
# Per HTTP request: Trino answers a poll within about a second, also while the query runs.
_REQUEST_TIMEOUT_SECONDS = 10

_log = logging.getLogger(__name__)


class CredentialsError(Exception):
    """The Trino password or certificate cannot be read. The text holds a path, never a value."""


@dataclass(frozen=True)
class UnknownValues:
    """Values of a filter that no zone, reserve or species in the data has."""

    field: Dimension
    values: list[str]


@dataclass(frozen=True)
class RequestResult:
    """`columns` names the values of each row; their order is not always that of the request."""

    columns: tuple[str, ...]
    rows: Sequence[tuple]
    loaded_days: frozenset[dt.date]
    unknown_values: list[UnknownValues]


def run_request(
    context: ServerContext, request: MetricRequest, limits: Limits = LIMITS
) -> RequestResult:
    """The rows for a request inside every limit; raises `Refusal` for any other.

    The loaded days are read first, so a Gold build that ends in between makes the answer look
    older than its values, not newer. A build that is still running, or that failed halfway, can
    make it look newer: ODP can write the loaded days before the metric's table (GMM-31).
    """
    catalog, dialect = context.catalog, context.dialect
    sql = prepare_sql(request, catalog, dialect, limits)
    values_sql = prepare_known_values(request, catalog, dialect, limits)
    info = catalog.metrics[request.metric]

    def check(name: str, check_sql: str) -> Sequence[tuple]:
        return _run(context, check_sql, limits, lambda hit, by: check_refusal(hit, by, name))

    export_days = check("which days are loaded", prepare_export_days(catalog, dialect, limits))
    loaded = frozenset(_as_date(day) for day, landed in export_days if landed)
    rows = _run(context, sql, limits, lambda hit, by: limit_refusal(hit, request, info, by))
    unknown = []
    for item, value_sql in values_sql:
        known = {value for (value,) in check("which filter values exist", value_sql)}
        if absent := [value for value in dict.fromkeys(item.values) if value not in known]:
            unknown.append(UnknownValues(item.field, absent))
    return RequestResult(output_columns(sql, dialect), rows, loaded, unknown)


def _run(
    context: ServerContext, sql: str, limits: Limits, refusal: Callable[[Limit, Limits], Refusal]
) -> Sequence[tuple]:
    if context.run_sql is None:
        raise RuntimeError("this server has no warehouse connection")
    try:
        rows = context.run_sql(sql)
    except LimitHit as hit:
        raise refusal(hit.limit, hit.limits) from None
    # The SQL asks for one row more than the limit. A cut answer would read as a complete one.
    if len(rows) > limits.max_rows:
        raise refusal(Limit.ROWS, limits)
    return rows


def _as_date(value: dt.date) -> dt.date:
    """A day comes back as a date on Trino and as a datetime on DuckDB."""
    return value.date() if isinstance(value, dt.datetime) else value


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


def check_credentials(secrets_dir: pathlib.Path) -> None:
    """Raise `CredentialsError` unless `connect_readonly` can read both of its files."""
    for path in (secrets_dir / "password", secrets_dir / "trino-cert.pem"):
        try:
            empty = not path.read_bytes().strip()
        except OSError as exc:
            raise CredentialsError(f"cannot read {path}: {exc.strerror}") from exc
        if empty:
            raise CredentialsError(f"{path} is empty")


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
