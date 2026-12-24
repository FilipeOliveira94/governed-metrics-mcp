"""How recent and complete the data behind an answer is (rule 5).

It reads which export days are loaded, never the metric's own rows: a day whose export failed can
still have rows from another day's export, and a loaded day can have none.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection
from dataclasses import dataclass

from governed_metrics_mcp.policy.allowlist import ARRIVAL, Arrival, Grain
from governed_metrics_mcp.policy.request import MetricRequest

# A day's export arrives at 02:00 on the next day, so its age is 1, or 2 before the morning load.
# A constant, like the limits: the MCP client that starts the server could change a setting and
# hide old data. Decided by Filipe.
MAX_AGE_DAYS = 2

_DAY = dt.timedelta(days=1)


@dataclass(frozen=True)
class DayRange:
    first: dt.date
    last: dt.date


@dataclass(frozen=True)
class Freshness:
    covers: DayRange
    as_of: dt.date | None
    missing_days: list[DayRange]
    newest_day: dt.date | None
    stale: bool


def check_freshness(
    request: MetricRequest, finest: Grain, loaded: Collection[dt.date], today: dt.date
) -> Freshness:
    """The state of the days behind an answer; `finest` is the metric's own grain.

    The rows of some metrics also come with exports after their period (`ARRIVAL`): the next day's
    or any later one. The as-of day and the missing days count those exports too.
    """
    arrival = ARRIVAL[request.metric]
    covers = covered_days(request, finest)
    newest = max(loaded, default=None)
    last = covers.last
    if arrival in (Arrival.NEXT_DAY, Arrival.NEXT_MONTH):
        last += _DAY
    if arrival in (Arrival.CHANGES_LATER, Arrival.NEXT_MONTH) and newest is not None:
        last = max(last, newest)
    behind = DayRange(covers.first, last)
    return Freshness(
        covers=covers,
        as_of=max((day for day in loaded if behind.first <= day <= behind.last), default=None),
        missing_days=_missing(behind, loaded),
        newest_day=newest,
        stale=newest is None or (today - newest).days > MAX_AGE_DAYS,
    )


def covered_days(request: MetricRequest, finest: Grain) -> DayRange:
    """The days the values include: MetricFlow widens a range to whole periods.

    A weekly metric at a coarser grain counts each week in the period of its Monday, so it leaves
    out the days before the first Monday and runs to the end of the last week.
    """
    grain = request.widened_to(finest)
    first, last = _first_day(request.start_date, grain), _last_day(request.end_date, grain)
    if finest is Grain.WEEK:
        first += _DAY * (-first.weekday() % 7)
        last += _DAY * (6 - last.weekday())
    return DayRange(first, last)


def _first_day(day: dt.date, grain: Grain) -> dt.date:
    match grain:
        case Grain.WEEK:
            return day - _DAY * day.weekday()
        case Grain.MONTH:
            return day.replace(day=1)
        case Grain.QUARTER:
            return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
        case Grain.YEAR:
            return day.replace(month=1, day=1)
        case _:
            return day


def _last_day(day: dt.date, grain: Grain) -> dt.date:
    if grain in (Grain.HOUR, Grain.DAY):
        return day
    # Longer than the period and shorter than two, from its first day: inside the next period.
    into_next = {Grain.WEEK: 7, Grain.MONTH: 31, Grain.QUARTER: 92, Grain.YEAR: 366}[grain]
    return _first_day(_first_day(day, grain) + _DAY * into_next, grain) - _DAY


def _missing(covers: DayRange, loaded: Collection[dt.date]) -> list[DayRange]:
    ranges: list[DayRange] = []
    day = covers.first
    while day <= covers.last:
        if day not in loaded:
            if ranges and ranges[-1].last == day - _DAY:
                ranges[-1] = DayRange(ranges[-1].first, day)
            else:
                ranges.append(DayRange(day, day))
        day += _DAY
    return ranges
