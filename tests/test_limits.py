"""GMM-9: how much a request may ask for, and what a refusal tells the agent to do instead."""

from __future__ import annotations

import datetime as dt
import re

import pytest
from fixtures.published import write_published

from governed_metrics_mcp.policy.allowlist import Dimension, Grain, Metric
from governed_metrics_mcp.policy.limits import LIMITS, Limit, Limits, check_range, limit_refusal
from governed_metrics_mcp.policy.prepare import prepare_sql
from governed_metrics_mcp.policy.refusal import Refusal
from governed_metrics_mcp.policy.request import MAX_FILTERS, MetricFilter, MetricRequest, Operator
from governed_metrics_mcp.semantic.catalog import MetricInfo, load_catalog
from governed_metrics_mcp.semantic.engine import Dialect

MONDAY = dt.date(2026, 11, 30)
PATROL, OCCUPANCY = Metric.PATROL_MINUTES, Metric.NAIVE_OCCUPANCY
ZONE, SPECIES = Dimension.ZONE_CODE, Dimension.SPECIES_NAME


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    return load_catalog(write_published(tmp_path_factory.mktemp("published")))


def request_(metric, grain, days, *dimensions, filters=()) -> MetricRequest:
    end = MONDAY + dt.timedelta(days=days - 1)
    return MetricRequest(metric, grain, MONDAY, end, dimensions, filters)


def test_the_approved_limits() -> None:
    """Filipe approved these on 2026-12-22, and the whole range on 2026-12-23; a change is a
    decision, not a refactoring."""
    assert dict(LIMITS.max_days) == {
        "hour": 31,
        "day": 366,
        "week": 1830,
        "month": 1830,
        "quarter": 1830,
        "year": 1830,
        "whole_range": 1830,
    }
    assert (LIMITS.max_rows, LIMITS.timeout_seconds, LIMITS.max_scan_bytes) == (5000, 30, 10**9)


@pytest.mark.parametrize("grain", list(Grain))
def test_the_longest_range_passes_and_one_day_more_is_refused(grain) -> None:
    info = MetricInfo(OCCUPANCY, None, "ratio", (), tuple(Grain), None)
    longest = LIMITS.max_days[grain]

    check_range(request_(OCCUPANCY, grain, longest), info, LIMITS)
    with pytest.raises(Refusal) as refusal:
        check_range(request_(OCCUPANCY, grain, longest + 1), info, LIMITS)

    assert refusal.value.rule == "time-range-limit"
    text = str(refusal.value)
    assert f"The range is {longest + 1:,} days; the limit at {grain} grain is {longest:,}" in text

    # Doing what the refusal says works: the number of days, and each grain it names.
    [days] = re.findall(r"Ask for ([\d,]+) days or fewer", text)
    check_range(request_(OCCUPANCY, grain, int(days.replace(",", ""))), info, LIMITS)
    named = re.findall(r"coarser grain: (.*)\.", text)
    assert bool(named) == (grain in ("hour", "day"))
    for name in named[0].split(", ") if named else ():
        check_range(request_(OCCUPANCY, Grain(name), longest + 1), info, LIMITS)


def test_no_grain_is_suggested_that_the_metric_or_the_range_does_not_allow(catalog) -> None:
    with pytest.raises(Refusal) as hourly:
        prepare_sql(request_(PATROL, Grain.HOUR, 92), catalog, Dialect.TRINO)
    assert str(hourly.value) == (
        "The range is 92 days; the limit at hour grain is 31 days."
        " Ask for 31 days or fewer per request, or use a coarser grain: day, week, month, quarter,"
        " year, whole_range."
    )
    with pytest.raises(Refusal) as whole:
        prepare_sql(request_(PATROL, Grain.WHOLE_RANGE, 2000), catalog, Dialect.TRINO)
    assert str(whole.value) == (
        "The range is 2,000 days; the limit at whole_range grain is 1,830 days."
        " Ask for 1,830 days or fewer per request."
    )

    every_grain = MetricInfo(OCCUPANCY, None, "ratio", (), tuple(Grain), None)
    with pytest.raises(Refusal, match=r"coarser grain: week, month, quarter, year, whole_range\."):
        check_range(request_(OCCUPANCY, Grain.HOUR, 400), every_grain, LIMITS)
    with pytest.raises(Refusal) as too_long:
        check_range(request_(OCCUPANCY, Grain.HOUR, 2000), every_grain, LIMITS)
    assert "coarser" not in str(too_long.value)


@pytest.mark.parametrize("dialect", list(Dialect))
def test_the_sql_asks_for_one_row_more_than_the_limit(catalog, dialect) -> None:
    request = request_(PATROL, Grain.HOUR, 31, ZONE)
    assert prepare_sql(request, catalog, dialect).rstrip().endswith("LIMIT 5001")
    small = Limits(max_rows=2)
    assert prepare_sql(request, catalog, dialect, small).rstrip().endswith("LIMIT 3")


@pytest.mark.parametrize("grain", list(Grain))
def test_every_allowed_range_fits_the_row_limit_without_dimensions(grain) -> None:
    hours = 24 if grain is Grain.HOUR else 1
    assert LIMITS.max_days[grain] * hours <= LIMITS.max_rows


ROWS = "The answer has more than 5,000 rows, the row limit."
TIME = "The query was stopped at the time limit of 30 s."
SCAN = "The query read more than the scan limit of 1 GB."
STUCK = (
    " This request cannot be made narrower: do not send it again, and tell the user which limit"
    " it reached."
)
ON_ZONE = (MetricFilter(field=ZONE, operator=Operator.IN, values=("Z1",)),)


@pytest.mark.parametrize(
    ("limit", "request_", "text"),
    [
        (
            Limit.ROWS,
            request_(OCCUPANCY, Grain.WEEK, 84, ZONE, SPECIES),
            f"{ROWS} To narrow the request: ask for a shorter range; or use a coarser grain"
            " (month, quarter, year, whole_range); or ask for fewer dimensions; or filter by"
            " zone__zone_code or species__scientific_name.",
        ),
        (
            Limit.ROWS,
            request_(PATROL, Grain.HOUR, 31, ZONE),
            f"{ROWS} To narrow the request: ask for a shorter range; or use a coarser grain (day,"
            " week, month, quarter, year, whole_range); or ask for fewer dimensions; or filter by"
            " zone__zone_code.",
        ),
        (
            Limit.ROWS,
            request_(PATROL, Grain.HOUR, 31, ZONE, filters=ON_ZONE),
            f"{ROWS} To narrow the request: ask for a shorter range; or use a coarser grain (day,"
            " week, month, quarter, year, whole_range); or ask for fewer dimensions.",
        ),
        # Seven days in one week: a shorter range still reads and returns that week.
        (
            Limit.ROWS,
            request_(OCCUPANCY, Grain.WEEK, 7, ZONE),
            f"{ROWS} To narrow the request: ask for fewer dimensions; or filter by"
            " zone__zone_code.",
        ),
        (
            Limit.TIMEOUT,
            request_(OCCUPANCY, Grain.WEEK, 84, ZONE),
            f"{TIME} To narrow the request: ask for a shorter range; or ask for fewer dimensions.",
        ),
        (
            Limit.SCAN,
            request_(OCCUPANCY, Grain.WEEK, 84),
            f"{SCAN} To narrow the request: ask for a shorter range.",
        ),
        # A sixth filter would be refused.
        (
            Limit.ROWS,
            request_(OCCUPANCY, Grain.WEEK, 84, SPECIES, filters=ON_ZONE * MAX_FILTERS),
            f"{ROWS} To narrow the request: ask for a shorter range; or use a coarser grain"
            " (month, quarter, year, whole_range); or ask for fewer dimensions.",
        ),
        # Each row is a group already, whatever the range.
        (
            Limit.ROWS,
            request_(OCCUPANCY, Grain.WHOLE_RANGE, 84, ZONE, SPECIES),
            f"{ROWS} To narrow the request: ask for fewer dimensions; or filter by"
            " zone__zone_code or species__scientific_name.",
        ),
        (
            Limit.TIMEOUT,
            request_(OCCUPANCY, Grain.WHOLE_RANGE, 84),
            f"{TIME} To narrow the request: ask for a shorter range.",
        ),
        # The same for 8 days in two weeks, but not for 7 in one, or for one day of patrols.
        (
            Limit.SCAN,
            request_(OCCUPANCY, Grain.WHOLE_RANGE, 8),
            f"{SCAN} To narrow the request: ask for a shorter range.",
        ),
        (Limit.SCAN, request_(OCCUPANCY, Grain.WHOLE_RANGE, 7), SCAN + STUCK),
        (
            Limit.SCAN,
            request_(PATROL, Grain.WHOLE_RANGE, 2),
            f"{SCAN} To narrow the request: ask for a shorter range.",
        ),
        (Limit.SCAN, request_(PATROL, Grain.WHOLE_RANGE, 1), SCAN + STUCK),
        # Without the dimension, the filter still reads its column.
        (Limit.SCAN, request_(PATROL, Grain.HOUR, 1, ZONE, filters=ON_ZONE), SCAN + STUCK),
        (
            Limit.TIMEOUT,
            request_(PATROL, Grain.HOUR, 1),
            TIME + STUCK.replace("do not send it again", "send it once more later"),
        ),
        (Limit.SCAN, request_(OCCUPANCY, Grain.YEAR, 31), SCAN + STUCK),
    ],
)
def test_a_refusal_names_its_limit_and_only_what_narrows_this_request(
    catalog, limit, request_, text
) -> None:
    refusal = limit_refusal(limit, request_, catalog.metrics[request_.metric], LIMITS)
    assert str(refusal) == text
    assert refusal.rule == limit.value


@pytest.mark.parametrize(
    ("grain", "first", "last", "next_"),
    [
        (Grain.HOUR, "2026-12-13", "2026-12-13", "2026-12-14"),
        (Grain.DAY, "2026-12-13", "2026-12-13", "2026-12-14"),
        (Grain.WEEK, "2026-12-28", "2027-01-03", "2027-01-04"),
        (Grain.MONTH, "2026-12-01", "2026-12-31", "2027-01-01"),
        (Grain.QUARTER, "2026-10-01", "2026-12-31", "2027-01-01"),
        (Grain.YEAR, "2026-01-01", "2026-12-31", "2027-01-01"),
    ],
)
def test_a_shorter_range_is_suggested_only_past_one_period(grain, first, last, next_) -> None:
    info = MetricInfo(OCCUPANCY, None, "ratio", (), tuple(Grain), None)
    first, last, next_ = (dt.date.fromisoformat(day) for day in (first, last, next_))

    def text(end: dt.date) -> str:
        return str(
            limit_refusal(Limit.SCAN, MetricRequest(OCCUPANCY, grain, first, end), info, LIMITS)
        )

    assert "shorter range" not in text(last)
    assert "shorter range" in text(next_)


@pytest.mark.parametrize(
    ("count", "text"), [(10**9, "1 GB"), (2_500_000, "2.5 MB"), (1000, "1 kB"), (1, "1 bytes")]
)
def test_the_scan_limit_is_written_with_a_unit(catalog, count, text) -> None:
    refusal = limit_refusal(
        Limit.SCAN,
        request_(PATROL, Grain.HOUR, 2),
        catalog.metrics[PATROL],
        Limits(max_scan_bytes=count),
    )
    assert f"the scan limit of {text}." in str(refusal)
