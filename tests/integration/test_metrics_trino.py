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
from collections.abc import Sequence

import pytest
from fixtures.published import write_published
from fixtures.query import answers, by_group
from fixtures.reference import (
    GOLD,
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
    # Inside a week and a month at both ends: the reference takes the days the answer names.
    Grain.WHOLE_RANGE: (dt.date(2025, 1, 15), dt.date(2026, 10, 6)),
}
CARBON = (Metric.AGB_CARBON, Metric.TOTAL_CARBON)
WHOLE = {"grain": Grain.WHOLE_RANGE}
# As many planting months as a request may cover.
PLANTED = {"start_date": "2021-10-03", "end_date": "2026-10-06"}
SURVIVAL = {
    30: Metric.SURVIVAL_30D,
    90: Metric.SURVIVAL_90D,
    365: Metric.SURVIVAL_365D,
}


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
    cases += [
        (grain, (dimension,)) for grain in (by, Grain.WHOLE_RANGE) for dimension in info.dimensions
    ]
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
        days = RANGES[grain]
        if grain is Grain.WHOLE_RANGE:
            days = [dt.date.fromisoformat(answered["covers"][end]) for end in ("first", "last")]
            assert days[0] <= RANGES[grain][0] and days[1] >= RANGES[grain][1]
        sql = reference_sql(metric, grain, dimensions, *days)
        expected = reference_rows(metric, grain, query(sql))
        assert any(value for _, value in expected), "no values: which Gold is this?"
        assert same(metric, answer_rows(answered, dimensions), expected), (grain, dimensions)
        groups += len(expected)
    print(f"{metric}: {len(cases)} answers, {groups} rows equal, {seconds / len(cases):.2f} s each")


@pytest.mark.parametrize("grain", [Grain.YEAR, Grain.WHOLE_RANGE])
@pytest.mark.parametrize("metric", [m for m, reference in REFERENCES.items() if reference.wrong])
def test_the_likeliest_wrong_formula_gives_another_result(query, metric, grain) -> None:
    right, wrong = (
        reference_rows(
            metric, grain, query(reference_sql(metric, grain, (), *RANGES[grain], wrong=is_wrong))
        )
        for is_wrong in (False, True)
    )
    if metric in CARBON and same(metric, right, wrong):
        pytest.skip("no zone has two measured months in this Gold: DuckDB alone tests that rule")
    assert not same(metric, right, wrong)


def survival_by_hand(query, check: int, zones: Sequence[str] = ()) -> float:
    """Survival over every planting month in Gold: the statement has no time range."""
    codes = ", ".join(f"'{zone}'" for zone in zones)
    [[value]] = query(
        "SELECT CAST(SUM(m.surviving_seedlings) AS DOUBLE) / NULLIF(SUM(m.seedlings_checked), 0)"  # noqa: S608
        f" FROM {GOLD}_restoration.mart_bioguardia_planting_survival m"
        f" LEFT JOIN {GOLD}_shared.dim_bioguardia_zones z ON z.zone_id = m.zone_id"
        f" WHERE m.check_day = {check}" + (f" AND z.zone_code IN ({codes})" if zones else "")
    )
    assert value is not None, "no checked planting: a null answer would prove nothing"
    return value


def in_zones(zones: Sequence[str]) -> dict:
    return {"filters": [{"field": "zone__zone_code", "operator": "in", "values": list(zones)}]}


def test_the_question_about_patrols_and_survival_in_the_same_zones(context, query) -> None:
    """Evaluation question q01, on the two weeks of this Gold: the 10 zones where patrols fell
    most, and their 90-day survival: each, together, and against all zones. Only zones with a
    checked planting are taken, so each of the 10 has a survival to compare."""
    planted = query(
        f"SELECT DISTINCT z.zone_code FROM {GOLD}_restoration.mart_bioguardia_planting_survival m"  # noqa: S608
        f" JOIN {GOLD}_shared.dim_bioguardia_zones z ON z.zone_id = m.zone_id"
        " WHERE m.check_day = 90 AND m.seedlings_checked > 0"
    )
    by_zone = {"dimensions": ["zone__zone_code"]}
    weeks = (("2026-09-28", "2026-10-04"), ("2026-10-05", "2026-10-11"))
    before, after = (
        by_group(found)
        for found in answers(
            context,
            [
                {"metric": Metric.PATROL_MINUTES, **WHOLE, **by_zone}
                | {"start_date": first, "end_date": last}
                for first, last in weeks
            ],
        )
    )
    change = {zone: after.get(zone, 0) - before.get(zone, 0) for (zone,) in planted}
    fell_most = sorted(change, key=lambda zone: (change[zone], zone))[:10]
    assert len(fell_most) == 10
    assert change[fell_most[0]] < 0

    asked = {"metric": Metric.SURVIVAL_90D, **WHOLE, **PLANTED}
    each, together, everywhere = answers(
        context, [asked | by_zone | in_zones(fell_most), asked | in_zones(fell_most), asked]
    )
    print(f"q01: {fell_most}, {by_group(each)}, {together['rows']}, {everywhere['rows']}")
    assert set(by_group(each)) == set(fell_most)
    for zone, value in by_group(each).items():
        assert value == pytest.approx(survival_by_hand(query, 90, [zone]), rel=1e-9)
    assert together["rows"] == [[pytest.approx(survival_by_hand(query, 90, fell_most), rel=1e-9)]]
    assert everywhere["rows"] == [[pytest.approx(survival_by_hand(query, 90), rel=1e-9)]]


def test_the_question_about_survival_in_one_zone(context, query) -> None:
    """Evaluation question q19: one zone, at each check, over every planting month."""
    [[zone]] = query(
        f"SELECT z.zone_code FROM {GOLD}_restoration.mart_bioguardia_planting_survival m"  # noqa: S608
        f" JOIN {GOLD}_shared.dim_bioguardia_zones z ON z.zone_id = m.zone_id"
        " WHERE m.seedlings_checked > 0 GROUP BY z.zone_code"
        " ORDER BY COUNT(DISTINCT m.check_day) DESC, COUNT(DISTINCT m.planted_month) DESC,"
        " z.zone_code LIMIT 1"
    )
    found = answers(
        context,
        [{"metric": metric, **WHOLE, **PLANTED} | in_zones([zone]) for metric in SURVIVAL.values()],
    )
    print(f"q19: {zone}, {[answered['rows'] for answered in found]}")
    for check, answered in zip(SURVIVAL, found, strict=True):
        assert answered["rows"] == [[pytest.approx(survival_by_hand(query, check, [zone]))]]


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
