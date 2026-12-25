"""GMM-9: the server's own time and scan limits stop queries on the real Trino.

Runs as the read-only `governed-metrics-mcp` user against the BioGuardia Gold of the ODP-187
history (`fixtures/history.py`). Never runs in CI. It takes about a minute, because one test waits
for the 30 s limit.

Run: `uv run pytest -m integration -s tests/integration/test_limits_trino.py`
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import time

import pytest
import trino
from fixtures.history import LAST_EXPORT, NO_VALUES, has_values
from fixtures.published import write_published
from fixtures.query import metric_only

from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.policy.limits import LIMITS, Limit, LimitHit, Limits
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MetricRequest
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.warehouse import connect_readonly, run_request, trino_runner

pytestmark = pytest.mark.integration

SECRETS_DIR = pathlib.Path(
    os.environ.get("GMM_TRINO_SECRETS_DIR", "~/.config/odp/trino/governed-metrics-mcp")
).expanduser()
# The rows of an export can belong to an older period: seedlings planted a year ago, an incident
# of August. So a metric's widest range starts earlier when its grain allows it. By hour it is the
# 31 days that a request may cover.
FIRST_DAYS = {
    Grain.HOUR: dt.date(2026, 11, 19),
    Grain.DAY: dt.date(2025, 12, 19),
    Grain.WEEK: dt.date(2026, 10, 26),
    Grain.MONTH: dt.date(2025, 1, 1),
}

# A thousand billion joined rows: hours of work, unless it is stopped.
_NUMBERS = "CROSS JOIN UNNEST(sequence(1, 10000)) AS {}(n)"
_JOINS = " ".join(_NUMBERS.format(name) for name in ("a", "b", "c"))
SLOW_SQL = f"SELECT count(*) FROM (VALUES 1) AS one(n) {_JOINS} WHERE a.n + b.n + c.n > 7"  # noqa: S608
SLOW_SCAN = (
    "SELECT count(patrol_minutes + a.n + b.n + c.n) FROM"  # noqa: S608
    f" iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage {_JOINS}"
)


def connect(**session_properties: str) -> trino.dbapi.Connection:
    conn = connect_readonly(
        SECRETS_DIR,
        os.environ.get("GMM_TRINO_HOST", "localhost"),
        int(os.environ.get("GMM_TRINO_PORT", "8443")),
    )
    conn._client_session.properties = session_properties
    return conn


@pytest.fixture(scope="module", autouse=True)
def credentials() -> None:
    if not (SECRETS_DIR / "password").is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


def widest(catalog, metric: Metric) -> MetricRequest:
    """Every row this Gold holds for the metric, or as many days as allowed, by every dimension."""
    info = catalog.metrics[metric]
    grain = info.grains[0]
    assert (LAST_EXPORT - FIRST_DAYS[grain]).days < LIMITS.max_days[grain]
    return MetricRequest(metric, grain, FIRST_DAYS[grain], LAST_EXPORT, info.dimensions)


def longest(catalog, metric: Metric) -> MetricRequest:
    """One value for as many days as a request may ask for."""
    days = LIMITS.max_days[Grain.WHOLE_RANGE]
    first = LAST_EXPORT - dt.timedelta(days=days - 1)
    return MetricRequest(metric, Grain.WHOLE_RANGE, first, LAST_EXPORT)


@pytest.mark.parametrize("ask", [widest, longest])
@pytest.mark.parametrize("metric", list(Metric))
def test_the_widest_request_reads_far_less_than_the_scan_limit(catalog, metric, ask) -> None:
    seen: dict = {}
    conn = connect()
    cursor = conn.cursor(stats_callback=seen.update)
    cursor.execute(prepare_sql(ask(catalog, metric), catalog, Dialect.TRINO))
    rows = cursor.fetchall()

    print(f"{metric}: {len(rows)} rows, {seen['physicalInputBytes']:,} bytes read")
    assert has_values(rows), NO_VALUES
    assert 0 < seen["physicalInputBytes"] < LIMITS.max_scan_bytes / 4


def test_a_normal_request_is_answered(catalog) -> None:
    context = ServerContext(catalog, Dialect.TRINO, trino_runner(connect))
    day = dt.date(2026, 12, 2)
    rows = run_request(context, MetricRequest(Metric.PATROL_MINUTES, Grain.HOUR, day, day)).rows
    assert has_values(rows), NO_VALUES
    assert len(rows) <= 24


@pytest.mark.parametrize(
    ("limits", "rule"),
    [(Limits(max_scan_bytes=1), "scan-limit"), (Limits(timeout_seconds=0), "timeout")],
)
def test_a_metric_query_past_a_limit_is_refused(catalog, limits, rule) -> None:
    context = ServerContext(catalog, Dialect.TRINO, metric_only(trino_runner(connect, limits)))
    with pytest.raises(Refusal, match="To narrow the request") as refusal:
        run_request(context, widest(catalog, Metric.PATROL_MINUTES))
    assert refusal.value.rule == rule


@pytest.mark.parametrize(
    ("sql", "limits", "limit", "seconds"),
    [
        (SLOW_SQL, LIMITS, Limit.TIMEOUT, (30, 35)),
        (SLOW_SCAN, Limits(max_scan_bytes=1), Limit.SCAN, (0, 10)),
    ],
    ids=["time", "scan"],
)
def test_a_running_query_is_stopped_on_trino_too(sql, limits, limit, seconds) -> None:
    opened = []

    def recorded() -> trino.dbapi.Connection:
        conn = connect()
        cursor = conn.cursor

        def keep(**kwargs):
            opened.append(cursor(**kwargs))
            return opened[-1]

        conn.cursor = keep
        return conn

    started = time.monotonic()
    with pytest.raises(LimitHit) as hit:
        trino_runner(recorded, limits)(sql)
    elapsed = time.monotonic() - started
    assert hit.value.limit is limit
    assert seconds[0] <= elapsed < seconds[1]

    # The client's word is not enough: ask Trino for the query again.
    [cursor] = opened
    query = cursor._query
    assert query.cancelled
    response = query._request.get(query._next_uri)
    gone = response.status_code in (404, 410)
    assert gone or response.json()["error"]["errorName"] == "USER_CANCELED"
    print(f"{limit}: stopped after {elapsed:.1f} s; Trino answers {response.status_code}")


@pytest.mark.parametrize(
    "session", [{"query_max_run_time": "1s"}, {"query_max_scan_physical_bytes": "1kB"}]
)
def test_trino_still_refuses_limits_from_this_user(session) -> None:
    """Why the limits are in the server. If this starts to pass, Trino could hold them too."""
    with pytest.raises(trino.exceptions.TrinoQueryError) as error:
        connect(**session).cursor().execute("SELECT 1")
    assert error.value.error_name == "PERMISSION_DENIED"
