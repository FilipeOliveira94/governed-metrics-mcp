"""GMM-5 P4: MetricFlow's SQL on Trino 484 equals hand-written reference SQL.

Runs as the read-only `governed-metrics-mcp` user on `iceberg_readonly`, against the
BioGuardia Gold of the ODP-187 history (`fixtures/history.py`). Never runs in CI.
The password and CA certificate are read from `~/.config/odp/trino/governed-metrics-mcp/` here and
go nowhere else.

Run: `uv run pytest -m integration -s tests/integration/test_proof_trino.py`
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import time

import pytest
from fixtures.history import CARBON_MONTHS, NO_VALUES, WEEKS, has_values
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


def whole_days(first: dt.date, last: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return dt.datetime.combine(first, dt.time()), dt.datetime.combine(last, dt.time(23, 59, 59))


PERIODS = {"semi_additive_period": whole_days(*CARBON_MONTHS)}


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
    start, end = PERIODS.get(query.key, whole_days(*WEEKS))
    started = time.perf_counter()
    sql = compiler.compile_sql(query.metrics, query.group_by, start, end, Dialect.TRINO)
    compiled = time.perf_counter()
    actual = fetch_rows(cursor, sql)
    ran = time.perf_counter()
    expected = fetch_rows(cursor, reference_sql(start, end)[query.key])

    assert has_values(expected), NO_VALUES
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
    assert latest_month_total, NO_VALUES
    assert measured > zones, "no zone has two measured months, so a plain sum would be right too"
    assert latest_month_total < plain_sum * 0.99
