"""GMM-9: each runner stops a query at its limits, and no tool reaches the warehouse another way."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import pathlib
import re
import time
import traceback

import certifi
import pytest
import trino
from fixtures import request_tool
from fixtures.gold_duckdb import build
from fixtures.published import write_published
from fixtures.scratch_log import scratch_log
from fixtures.trino_standin import PASSWORD, Poll, trino_standin
from mcp import Client

import governed_metrics_mcp
from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.policy.limits import Limit, LimitHit, Limits
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.app import create_server
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.warehouse import (
    connect_readonly,
    duckdb_runner,
    run_request,
    trino_runner,
)

# Minutes of work on any machine, unless it is stopped.
SLOW_SQL = "SELECT sum(a.range * b.range) FROM range(10000000) a, range(1000000) b"
# The proof period has four hours with patrol minutes.
REQUEST = MetricRequest(
    Metric.PATROL_MINUTES, Grain.HOUR, dt.date(2026, 11, 30), dt.date(2026, 12, 13)
)


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


@pytest.fixture(scope="module")
def conn():
    connection = build()
    yield connection
    connection.close()


def test_exactly_the_row_limit_is_answered_and_one_more_is_refused(catalog, conn) -> None:
    context = ServerContext(catalog, Dialect.DUCKDB, duckdb_runner(conn))

    assert len(run_request(context, REQUEST, Limits(max_rows=4))) == 4
    with pytest.raises(Refusal, match="more than 3 rows") as refusal:
        run_request(context, REQUEST, Limits(max_rows=3))
    assert refusal.value.rule == "row-limit"


def test_the_default_row_limit_holds_when_the_sql_limit_is_ignored(catalog) -> None:
    def context(count: int) -> ServerContext:
        return ServerContext(catalog, Dialect.DUCKDB, lambda sql: [("t", 1.0)] * count)

    assert len(run_request(context(5000), REQUEST)) == 5000
    with pytest.raises(Refusal, match="more than 5,000 rows"):
        run_request(context(5001), REQUEST)


def test_a_slow_duckdb_query_is_interrupted_and_the_next_one_works(conn) -> None:
    run = duckdb_runner(conn, Limits(timeout_seconds=0.3))

    started = time.monotonic()
    with pytest.raises(LimitHit) as hit:
        run(SLOW_SQL)
    assert hit.value.limit is Limit.TIMEOUT
    assert 0.3 <= time.monotonic() - started < 10

    assert run("SELECT 42") == [(42,)]


def test_a_duckdb_error_is_not_taken_for_a_limit(conn) -> None:
    with pytest.raises(Exception, match="no_such_table") as error:
        duckdb_runner(conn)("SELECT * FROM no_such_table")
    assert not isinstance(error.value, LimitHit)


def call(run_sql, catalog, **changes):
    """What an MCP client gets from a tool on this runner."""
    server = create_server(
        ServerContext(catalog, Dialect.TRINO, run_sql), [request_tool.register], scratch_log()
    )

    async def session():
        async with Client(server) as client:
            return await client.call_tool(request_tool.NAME, request_tool.ARGUMENTS | changes)

    return asyncio.run(session())


def test_an_agent_reads_which_limit_the_query_reached(catalog, conn) -> None:
    slow = duckdb_runner(conn, Limits(timeout_seconds=0.2))
    result = call(lambda sql: slow(SLOW_SQL), catalog)
    assert result.is_error
    assert "stopped at the time limit of 0.2 s. To narrow the request" in result.content[0].text

    with trino_standin(Poll(scanned=2_000)) as standin:
        result = call(trino_runner(standin.connect, Limits(max_scan_bytes=1_000)), catalog)
    assert result.is_error
    assert "more than the scan limit of 1 kB. To narrow the request" in result.content[0].text


@pytest.mark.parametrize("missing", ["start_date", "end_date"])
def test_a_request_without_a_time_range_never_runs(catalog, missing) -> None:
    ran = []
    server = create_server(
        ServerContext(catalog, Dialect.DUCKDB, ran.append), [request_tool.register], scratch_log()
    )
    arguments = {k: v for k, v in request_tool.ARGUMENTS.items() if k != missing}

    async def session():
        async with Client(server) as client:
            return await client.call_tool(request_tool.NAME, arguments)

    result = asyncio.run(session())
    assert result.is_error
    assert missing in result.content[0].text
    assert ran == []


def test_trino_rows_come_back_as_tuples() -> None:
    polls = Poll(), Poll(scanned=900, rows=[[1.5]]), Poll(scanned=1000, rows=[[2.5]], final=True)
    with trino_standin(*polls) as standin:
        # Exactly the limit passes.
        run = trino_runner(standin.connect, Limits(max_scan_bytes=1000))
        assert run("SELECT 1") == [(1.5,), (2.5,)]
    assert standin.requests == ["POST", "GET", "GET"]


@pytest.mark.parametrize(
    ("polls", "limits", "limit"),
    [
        ([Poll(), Poll(scanned=1001)], Limits(max_scan_bytes=1000), Limit.SCAN),
        # Past the limit only after the first rows, while the client fetches the rest.
        (
            [Poll(rows=[[1.0]]), Poll(scanned=1001, rows=[[2.0]])],
            Limits(max_scan_bytes=1000),
            Limit.SCAN,
        ),
        ([Poll(seconds=0.05)], Limits(timeout_seconds=0.3), Limit.TIMEOUT),
        ([Poll(rows=[[1.0]], seconds=0.05)], Limits(timeout_seconds=0.3), Limit.TIMEOUT),
    ],
    ids=["scan", "scan_while_fetching", "time", "time_while_fetching"],
)
def test_a_trino_query_past_a_limit_is_cancelled(polls, limits, limit) -> None:
    with trino_standin(*polls) as standin:
        started = time.monotonic()
        with pytest.raises(LimitHit) as hit:
            trino_runner(standin.connect, limits)("SELECT 1")
        assert time.monotonic() - started < 5
    assert hit.value.limit is limit
    assert standin.requests.count("DELETE") == 1
    assert standin.requests[-1] == "DELETE"


def test_a_failed_cancel_is_logged_and_the_limit_is_still_named(caplog) -> None:
    with trino_standin(Poll(scanned=1001)) as standin:
        standin.cancel_status = 500
        with pytest.raises(LimitHit):
            trino_runner(standin.connect, Limits(max_scan_bytes=1000))("SELECT 1")
        assert standin.requests[-1] == "DELETE"
    assert "could not be cancelled" in caplog.text


def test_a_trino_query_that_finished_past_the_scan_limit_is_refused() -> None:
    with trino_standin(Poll(scanned=1001, rows=[[1.0]], final=True)) as standin:
        with pytest.raises(LimitHit) as hit:
            trino_runner(standin.connect, Limits(max_scan_bytes=1000))("SELECT 1")
    assert hit.value.limit is Limit.SCAN


def test_a_trino_error_stays_hidden_from_the_agent(catalog) -> None:
    with trino_standin(Poll(error="GENERIC_INTERNAL_ERROR")) as standin:
        result = call(trino_runner(standin.connect), catalog)
    assert result.is_error
    assert "GENERIC" not in result.content[0].text
    assert "warehouse" not in result.content[0].text


def test_the_password_reaches_no_error_or_log(tmp_path, capfd, caplog) -> None:
    (tmp_path / "password").write_text(f"{PASSWORD}\n")
    # Any valid certificate bundle: nothing listens on the port.
    (tmp_path / "trino-cert.pem").write_bytes(pathlib.Path(certifi.where()).read_bytes())
    caplog.set_level("DEBUG")

    with pytest.raises(trino.exceptions.TrinoConnectionError) as error:
        trino_runner(lambda: connect_readonly(tmp_path, port=1))("SELECT 1")

    header = base64.b64encode(f"governed-metrics-mcp:{PASSWORD}".encode()).decode()
    seen = (
        "".join(traceback.format_exception(error.value)) + caplog.text + "".join(capfd.readouterr())
    )
    assert "failed to execute" in seen
    assert PASSWORD not in seen
    assert header not in seen


def test_the_connection_is_the_read_only_user_over_checked_https(tmp_path) -> None:
    (tmp_path / "password").write_text(PASSWORD)
    conn = connect_readonly(tmp_path)

    assert (conn.host, conn.port, conn.user) == ("localhost", 8443, "governed-metrics-mcp")
    assert (conn.http_scheme, conn.catalog) == ("https", "iceberg_readonly")
    assert conn._http_session.verify == str(tmp_path / "trino-cert.pem")
    # One attempt of 10 s per request: retries would stretch the time limit.
    assert (conn.request_timeout, conn.max_attempts) == (10, 1)


def test_only_the_warehouse_module_runs_sql() -> None:
    """A tool that calls `run_sql` or opens a connection itself would skip the limits."""
    root = pathlib.Path(governed_metrics_mcp.__file__).parent
    used = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if re.search(
            r"run_sql|(duckdb|trino)_runner|connect_readonly|\b(import|from) (duckdb|trino)\b",
            path.read_text(),
        )
    }
    assert used == {"server/context.py", "server/warehouse.py"}
