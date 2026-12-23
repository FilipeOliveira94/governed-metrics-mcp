"""GMM-5 P4: MetricFlow's SQL on Trino 484 equals hand-written reference SQL.

Runs as the read-only `governed-metrics-mcp` user on `iceberg_readonly`, against the
BioGuardia Gold of the ODP Compose stack. Needs the stack with Gold and the time spines
built; never runs in CI. The password and CA certificate are read from
`~/.config/odp/trino/governed-metrics-mcp/` here and go nowhere else.

Run: `uv run pytest -m integration -s tests/integration/test_proof_trino.py`
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import time

import pytest
from fixtures.proof import (
    GOLD,
    MANIFEST_PATH,
    PROOF_QUERIES,
    assert_rows_match,
    fetch_rows,
    reference_sql,
)

from governed_metrics_mcp.semantic.engine import Dialect, MetricCompiler

pytestmark = pytest.mark.integration

SECRETS_DIR = pathlib.Path(
    os.environ.get("GMM_TRINO_SECRETS_DIR", "~/.config/odp/trino/governed-metrics-mcp")
).expanduser()
USER = "governed-metrics-mcp"

# Two whole ISO weeks around the days that the ODP-201 Gold holds (2026-10-01 to 10-06).
START = dt.datetime(2026, 9, 28)
END = dt.datetime(2026, 10, 11, 23, 59, 59)
PERIODS = {
    "semi_additive_period": (dt.datetime(2026, 9, 1), dt.datetime(2026, 10, 31, 23, 59, 59)),
}


@pytest.fixture(scope="module")
def cursor():
    trino = pytest.importorskip("trino")
    password_file, ca_file = SECRETS_DIR / "password", SECRETS_DIR / "trino-cert.pem"
    if not password_file.is_file() or not ca_file.is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")
    conn = trino.dbapi.connect(
        host=os.environ.get("GMM_TRINO_HOST", "localhost"),
        port=int(os.environ.get("GMM_TRINO_PORT", "8443")),
        user=USER,
        http_scheme="https",
        auth=trino.auth.BasicAuthentication(USER, password_file.read_text().strip()),
        verify=str(ca_file),
        catalog=GOLD,
        request_timeout=60,
    )
    yield conn.cursor()
    conn.close()


@pytest.fixture(scope="module")
def compiler() -> MetricCompiler:
    return MetricCompiler(MANIFEST_PATH.read_text())


def test_trino_is_484(cursor) -> None:
    # The user cannot read the `system` catalog; version() is a built-in function.
    cursor.execute("SELECT version()")
    assert cursor.fetchall() == [["484"]]


@pytest.mark.parametrize("query", PROOF_QUERIES, ids=lambda q: q.key)
def test_trino_results_equal_reference_sql(cursor, compiler, query) -> None:
    start, end = PERIODS.get(query.key, (START, END))
    started = time.perf_counter()
    sql = compiler.compile_sql(query.metrics, query.group_by, start, end, Dialect.TRINO)
    compiled = time.perf_counter()
    actual = fetch_rows(cursor, sql)
    ran = time.perf_counter()
    expected = fetch_rows(cursor, reference_sql(start, end)[query.key])

    assert any(row[-1] is not None for row in expected), (
        "the reference returned no values: is BioGuardia Gold built for the period?"
    )
    assert_rows_match(query.key, actual, expected)
    # On a pass, counts and timings only; a failure message shows the differing aggregate rows.
    print(
        f"{query.key}: {len(actual)} rows equal; compile {compiled - started:.3f}s,"
        f" Trino {ran - compiled:.3f}s"
    )


def test_semi_additive_period_differs_from_a_plain_sum(cursor) -> None:
    """Without this, the semi-additive comparison could pass on data that never tests it."""
    start, end = PERIODS["semi_additive_period"]
    [(latest_month_total,)] = fetch_rows(cursor, reference_sql(start, end)["semi_additive_period"])
    [(plain_sum, measured, zones)] = fetch_rows(
        cursor,
        f"""SELECT SUM(total_carbon_stock_mg), COUNT(total_carbon_stock_mg),
                COUNT(DISTINCT CASE WHEN total_carbon_stock_mg IS NOT NULL THEN zone_id END)
            FROM {GOLD}.bioguardia_restoration.mart_bioguardia_carbon_stock
            WHERE month_start BETWEEN date '{start.date()}' AND date '{end.date()}'""",  # noqa: S608 (fixed dates)
    )
    if measured == zones:
        pytest.skip("no zone has two measured months in this Gold; the DuckDB fixture has them")
    assert latest_month_total < plain_sum * 0.99
