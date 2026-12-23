"""GMM-13: every served metric equals hand-written SQL on the real Trino, for fixed dates.

The server's own `query_metric`, called over MCP, against the statements in `fixtures/reference.py`,
as the read-only `governed-metrics-mcp` user. The Gold is the ODP-201 one: the exports of 1 to 6
October 2026 without the 5th, seed 7, scale 0.1. For another Gold, change `RANGES`. Never runs in
CI.

Run: `uv run pytest -m integration -s tests/integration/test_metrics_trino.py`
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib
import time

import pytest
from fixtures.published import write_published
from fixtures.query import answers
from fixtures.reference import (
    REFERENCES,
    answer_rows,
    reference_rows,
    reference_sql,
    same,
)

from governed_metrics_mcp.__main__ import DEFAULT_TRINO_DIR
from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.semantic.catalog import load_catalog
from governed_metrics_mcp.semantic.engine import Dialect
from governed_metrics_mcp.server.context import ServerContext
from governed_metrics_mcp.server.warehouse import connect_readonly, trino_runner

pytestmark = pytest.mark.integration

SECRETS_DIR = pathlib.Path(os.environ.get("GMM_TRINO_SECRETS_DIR", DEFAULT_TRINO_DIR)).expanduser()

# Whole periods that hold the rows of this Gold. The rows of an export can belong to an older
# period: seedlings planted a year ago, incidents of August, the surveys of September.
_YEARS = (dt.date(2025, 1, 1), dt.date(2026, 12, 31))
RANGES = {
    Grain.HOUR: (dt.date(2026, 10, 1), dt.date(2026, 10, 6)),
    Grain.DAY: (dt.date(2026, 9, 1), dt.date(2026, 10, 6)),
    Grain.WEEK: (dt.date(2026, 9, 28), dt.date(2026, 10, 11)),
    Grain.MONTH: _YEARS,
    Grain.QUARTER: _YEARS,
    Grain.YEAR: _YEARS,
}
CARBON = (Metric.AGB_CARBON, Metric.TOTAL_CARBON)


@pytest.fixture(scope="module")
def query():
    if not (SECRETS_DIR / "password").is_file():
        pytest.skip(f"no Trino credentials in {SECRETS_DIR}")

    def run(sql: str) -> list[tuple]:
        cursor = connect_readonly(SECRETS_DIR).cursor()
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]

    return run


@pytest.fixture(scope="module")
def context(query, tmp_path_factory):
    catalog = load_catalog(write_published(tmp_path_factory.mktemp("published")))
    return ServerContext(
        catalog, Dialect.TRINO, trino_runner(lambda: connect_readonly(SECRETS_DIR)), dt.date.today
    )


@pytest.mark.parametrize("metric", list(Metric))
def test_a_metric_equals_its_reference_at_every_grain_and_by_every_dimension(
    context, query, metric
) -> None:
    info = context.catalog.metrics[metric]
    # By hour every zone is too many rows; by day MetricFlow would drop the last day's hours.
    by = info.grains[1] if info.grains[0] is Grain.HOUR else info.grains[0]
    cases = [(grain, ()) for grain in info.grains]
    cases += [(by, (dimension,)) for dimension in info.dimensions]
    requests = [
        {
            "metric": metric,
            "grain": grain,
            "start_date": str(RANGES[grain][0]),
            "end_date": str(RANGES[grain][1]),
            "dimensions": list(dimensions),
        }
        for grain, dimensions in cases
    ]
    started = time.perf_counter()
    found = answers(context, requests)
    seconds = time.perf_counter() - started

    groups = 0
    for (grain, dimensions), answered in zip(cases, found, strict=True):
        sql = reference_sql(metric, grain, dimensions, *RANGES[grain])
        expected = reference_rows(metric, grain, query(sql))
        assert any(value for _, value in expected), "no values: which Gold is this?"
        assert same(metric, answer_rows(answered, dimensions), expected), (grain, dimensions)
        groups += len(expected)
    print(f"{metric}: {len(cases)} answers, {groups} rows equal, {seconds / len(cases):.2f} s each")


@pytest.mark.parametrize("metric", [m for m, reference in REFERENCES.items() if reference.wrong])
def test_the_likeliest_wrong_formula_gives_another_result(context, query, metric) -> None:
    grain = context.catalog.metrics[metric].grains[-1]
    right, wrong = (
        reference_rows(
            metric, grain, query(reference_sql(metric, grain, (), *RANGES[grain], wrong=is_wrong))
        )
        for is_wrong in (False, True)
    )
    if metric in CARBON and same(metric, right, wrong):
        pytest.skip("no zone has two measured months in this Gold: DuckDB alone tests that rule")
    assert not same(metric, right, wrong)


def test_a_gap_after_the_period_is_reported(context) -> None:
    """September's alerts are validated in October, and the export of 5 October failed."""
    [found] = answers(
        context,
        [
            {
                "metric": Metric.DAYS_TO_VALIDATION,
                "grain": Grain.MONTH,
                "start_date": "2026-09-01",
                "end_date": "2026-09-30",
            }
        ],
    )
    assert found["as_of"] == "2026-10-06"
    assert found["missing_days"] == [
        {"first": "2026-09-01", "last": "2026-09-30"},
        {"first": "2026-10-05", "last": "2026-10-05"},
    ]
