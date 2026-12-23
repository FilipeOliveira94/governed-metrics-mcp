"""GMM-11: the days an answer covers, the ones missing, and when the data is old (rule 5)."""

from __future__ import annotations

import calendar
import datetime as dt

import pytest

from governed_metrics_mcp.policy.allowlist import Grain, Metric
from governed_metrics_mcp.policy.freshness import (
    MAX_AGE_DAYS,
    DayRange,
    check_freshness,
    covered_days,
)
from governed_metrics_mcp.policy.request import MetricRequest

DAY = dt.timedelta(days=1)


def day(text: str) -> dt.date:
    return dt.date.fromisoformat(f"2026-{text}")


def days(first: str, last: str, without: tuple[str, ...] = ()) -> set[dt.date]:
    count = (day(last) - day(first)).days + 1
    return {day(first) + n * DAY for n in range(count)} - {day(text) for text in without}


def request(first: str, last: str, grain: Grain = Grain.HOUR) -> MetricRequest:
    return MetricRequest(Metric.PATROL_MINUTES, grain, day(first), day(last))


def ranges(found: list[DayRange]) -> list[tuple[str, str]]:
    return [(f"{r.first:%m-%d}", f"{r.last:%m-%d}") for r in found]


@pytest.mark.parametrize(
    ("loaded", "as_of", "missing"),
    [
        (days("10-01", "10-22"), "10-13", []),
        (days("10-01", "10-22", ("10-12",)), "10-13", [("10-12", "10-12")]),
        (
            days("10-01", "10-22", ("10-11", "10-13")),
            "10-12",
            [("10-11", "10-11"), ("10-13", "10-13")],
        ),
        (days("10-12", "10-22"), "10-13", [("10-11", "10-11")]),
        (days("10-01", "10-11"), "10-11", [("10-12", "10-13")]),
        (days("10-14", "10-22"), None, [("10-11", "10-13")]),
        (days("10-01", "10-10"), None, [("10-11", "10-13")]),
        (set(), None, [("10-11", "10-13")]),
    ],
    ids=[
        "all_loaded",
        "gap_inside",
        "gaps_at_both_ends",
        "before_the_first_export",
        "after_the_last_export",
        "all_before_the_first",
        "all_after_the_last",
        "nothing_loaded",
    ],
)
def test_as_of_and_missing_days(loaded, as_of, missing) -> None:
    fresh = check_freshness(request("10-11", "10-13"), Grain.HOUR, loaded, day("10-23"))
    assert fresh.as_of == (day(as_of) if as_of else None)
    assert ranges(fresh.missing_days) == missing
    assert fresh.newest_day == max(loaded, default=None)


@pytest.mark.parametrize(
    ("grain", "finest", "covers"),
    [
        (Grain.HOUR, Grain.HOUR, ("2026-12-02", "2026-12-09")),
        (Grain.DAY, Grain.DAY, ("2026-12-02", "2026-12-09")),
        (Grain.WEEK, Grain.DAY, ("2026-11-30", "2026-12-13")),
        (Grain.WEEK, Grain.WEEK, ("2026-11-30", "2026-12-13")),
        (Grain.MONTH, Grain.DAY, ("2026-12-01", "2026-12-31")),
        (Grain.QUARTER, Grain.MONTH, ("2026-10-01", "2026-12-31")),
        (Grain.YEAR, Grain.MONTH, ("2026-01-01", "2026-12-31")),
        # Whole weeks, counted in the period of their Monday.
        (Grain.MONTH, Grain.WEEK, ("2026-12-07", "2027-01-03")),
        (Grain.QUARTER, Grain.WEEK, ("2026-10-05", "2027-01-03")),
        (Grain.YEAR, Grain.WEEK, ("2026-01-05", "2027-01-03")),
    ],
)
def test_the_answer_covers_whole_periods(grain, finest, covers) -> None:
    found = covered_days(request("12-02", "12-09", grain), finest)
    assert (str(found.first), str(found.last)) == covers


@pytest.mark.parametrize("grain", [Grain.WEEK, Grain.MONTH, Grain.QUARTER, Grain.YEAR])
def test_the_last_day_of_a_period_is_right_for_every_day_of_a_leap_year(grain) -> None:
    for number in range(366):
        date = dt.date(2028, 1, 1) + number * DAY
        found = covered_days(MetricRequest(Metric.PATROL_MINUTES, grain, date, date), Grain.DAY)
        months = {
            Grain.MONTH: (date.month, date.month),
            Grain.QUARTER: ((date.month - 1) // 3 * 3 + 1, (date.month - 1) // 3 * 3 + 3),
            Grain.YEAR: (1, 12),
        }
        if grain is Grain.WEEK:
            assert found.first <= date <= found.last
            assert (found.first.weekday(), found.last - found.first) == (0, 6 * DAY)
        else:
            first, last = months[grain]
            assert found.first == dt.date(2028, first, 1)
            assert found.last == dt.date(2028, last, calendar.monthrange(2028, last)[1])


def test_data_is_stale_past_the_allowed_age_whatever_the_range() -> None:
    assert MAX_AGE_DAYS == 2  # approved by Filipe
    loaded = days("10-01", "10-22")
    for first, last in (("10-01", "10-15"), ("10-22", "10-31"), ("08-01", "08-02")):
        for today, stale in (("10-22", False), ("10-24", False), ("10-25", True), ("12-22", True)):
            fresh = check_freshness(request(first, last), Grain.HOUR, loaded, day(today))
            assert fresh.stale is stale, (first, today)


def test_no_loaded_day_at_all_is_stale() -> None:
    fresh = check_freshness(request("10-01", "10-02"), Grain.HOUR, set(), day("10-03"))
    assert (fresh.newest_day, fresh.stale) == (None, True)
